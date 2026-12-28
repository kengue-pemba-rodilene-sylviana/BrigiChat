from types import SimpleNamespace
from django.conf import settings
from datetime import timedelta
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.http import JsonResponse, FileResponse, Http404, HttpResponse, StreamingHttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_http_methods
from django.core.paginator import Paginator
from django.core.files.storage import default_storage
from django.utils.http import content_disposition_header
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Max, Prefetch
from django.core.mail import send_mail
from ChatBrigi.noyau.decorateurs import login_required, client_required, _get_user, admin_required
from ChatBrigi.noyau.rate_limit import rate_limit, par_ip, par_utilisateur
from ChatBrigi.models import (
    Blocage, Utilisateur, AuditLog, Signalement, ExportLog, Publication, ImagePublication,
    VideoPublication,
    Like, Commentaire, Abonnement, Story, VueStory, Conversation,
    ParticipantConversation, PreferenceConversation, Message, PieceJointe, MessageLu, MessageVocal,
    EcouteVocal, Appel, ParticipantAppel, SignalisationAppel,
    TentativeConnexion, Notification, PasswordResetToken, Reel, LikeReel,
    CommentaireReel, PreferenceMessage,
)
from ChatBrigi.noyau.validation import (
    valider_username, valider_email, valider_mot_de_passe, valider_publication,
    valider_commentaire, valider_message_texte, valider_fichier_vocal,
    valider_image, valider_video_publication, erreurs_vers_dict, valider_confirmation_mdp,
    valider_username_ou_email,
)
import json, csv, io, os, uuid, re, secrets, urllib.parse, urllib.request
from django.db.models.functions import TruncDate

MAX_ECHECS = 5
DUREE_BLOCAGE = timedelta(minutes=15)

def _ip(request):
    # REMOTE_ADDR est la seule source fiable sans liste explicite de proxys de confiance.
    return request.META.get("REMOTE_ADDR", "")


def _bloque(identifiant):
    t = TentativeConnexion.objects.filter(identifiant=identifiant).first()
    if t and t.bloque_jusqua and t.bloque_jusqua > timezone.now():
        return True
    return False


def _enregistrer_echec(identifiant):
    t, _ = TentativeConnexion.objects.get_or_create(identifiant=identifiant)
    maintenant = timezone.now()
    if (t.bloque_jusqua and t.bloque_jusqua <= maintenant) or (maintenant - t.dernier_echec > DUREE_BLOCAGE):
        t.nb_echecs = 0
        t.bloque_jusqua = None
    t.nb_echecs += 1
    if t.nb_echecs >= MAX_ECHECS:
        t.bloque_jusqua = timezone.now() + DUREE_BLOCAGE
        t.nb_echecs = 0
    t.save()


def _reinitialiser_echecs(identifiant):
    TentativeConnexion.objects.filter(identifiant=identifiant).delete()


@require_http_methods(["GET", "POST"])
@rate_limit(par_ip, max_appels=5, fenetre_sec=3600)
def inscription(request):
    if request.method == "GET":
        return render(request, "comptes/inscription.html", {"csrf": True})

    data = request.POST
    erreurs = {}

    err = valider_username(data.get("username", ""))
    if err: erreurs["username"] = err
    err = valider_email(data.get("email", ""))
    if err: erreurs["email"] = err
    err = valider_mot_de_passe(data.get("password", ""), role="client")
    if err: erreurs["password"] = err
    if data.get("username", "").strip().lower() in data.get("password", "").lower() and data.get("username", "").strip():
        erreurs["password"] = "Le mot de passe ne doit pas contenir votre nom d'utilisateur."
    if data.get("password") != data.get("password2"):
        erreurs["password2"] = "Les mots de passe ne correspondent pas."

    if not erreurs:
        if Utilisateur.objects.filter(username__iexact=data["username"]).exists():
            erreurs["username"] = "Ce nom d'utilisateur est déjà pris."
        if Utilisateur.objects.filter(email=data["email"].lower()).exists():
            erreurs["email"] = "Cet e-mail est déjà utilisé."

    if erreurs:
        return render(request, "comptes/inscription.html", {"erreurs": erreurs, "data": data}, status=400)

    u = Utilisateur(
        username=data["username"],
        email=data["email"].lower(),
        role=Utilisateur.ROLE_CLIENT,
    )
    u.set_password(data["password"])
    u.save()
    request.session["user_id"] = u.id
    request.session.cycle_key()
    return redirect("/")


@require_http_methods(["GET", "POST"])
def connexion(request):
    if request.method == "GET":
        return render(request, "comptes/connexion.html")

    username = request.POST.get("username", "").strip()
    password = request.POST.get("password", "")
    ip = _ip(request)

    # Anti-brute-force
    if _bloque(username) or _bloque(ip):
        return render(request, "comptes/connexion.html",
                      {"erreur": "Trop de tentatives. Réessayez dans 15 minutes."},
                      status=429)

    # Recherche du compte
    u = Utilisateur.objects.filter(username=username).first()
    if not u or not u.password_hash:
        _enregistrer_echec(username)
        _enregistrer_echec(ip)
        return render(request, "comptes/connexion.html",
                      {"erreur": "Identifiants invalides."}, status=400)

    if not u.check_password(password):
        _enregistrer_echec(username)
        _enregistrer_echec(ip)
        return render(request, "comptes/connexion.html",
                      {"erreur": "Identifiants invalides."}, status=400)

    if u.is_blocked or not u.is_active:
        return render(request, "comptes/compte_bloque.html", status=403)

    # Mot de passe admin : longueur minimale imposée
    if u.role == Utilisateur.ROLE_ADMIN and len(password) < 12:
        return render(request, "comptes/connexion.html",
                      {"erreur": "Le mot de passe administrateur doit contenir au moins 12 caractères."},
                      status=400)

    _reinitialiser_echecs(username)
    _reinitialiser_echecs(ip)

    # Ouverture de session
    request.session.flush()
    request.session["user_id"] = u.id
    request.session.cycle_key()
    u.marquer_en_ligne()

    # Redirection selon le rôle
    if u.role == Utilisateur.ROLE_ADMIN:
        request.session["admin_authenticated"] = True
        request.session["admin_last_activity"] = timezone.now().timestamp()
        AuditLog.objects.create(auteur=u, action="connexion_admin", ip=ip)
        return redirect("admin_dashboard")

    return redirect("fil")


@require_http_methods(["POST"])
def deconnexion(request):
    u = _get_user(request)
    if u:
        u.marquer_hors_ligne()
    request.session.flush()
    return redirect("/connexion/")


@login_required
def profil(request, username):
    u = Utilisateur.objects.filter(username=username).first()
    if not u or not u.is_active or u.is_blocked:
        return render(request, "noyau/404.html", status=404)
    publications = Publication.objects.filter(auteur=u, est_supprimee=False).prefetch_related("images", "videos").order_by("-date_creation")
    photos = ImagePublication.objects.filter(publication__auteur=u, publication__est_supprimee=False).select_related("publication").order_by("-publication__date_creation")[:30]
    stories = Story.objects.filter(auteur=u, date_expiration__gt=timezone.now()).order_by("-date_creation")
    reels = Reel.objects.filter(auteur=u, est_actif=True).order_by("-date_creation")
    return render(request, "comptes/profil.html", {
        "profil": u, "publications": publications, "photos": photos, "stories": stories, "reels": reels,
        "nb_publications": Publication.objects.filter(auteur=u, est_supprimee=False).count(),
        "nb_amis": Utilisateur.objects.filter(
            abonnements__suivi=u,
            abonnes__abonne=u,
            role=Utilisateur.ROLE_CLIENT,
            is_active=True,
            is_blocked=False,
        ).distinct().count(),
        "nb_abonnes": Abonnement.objects.filter(suivi=u).count(),
        "nb_abonnements": Abonnement.objects.filter(abonne=u).count(),
        "est_abonne": Abonnement.objects.filter(abonne=request.user, suivi=u).exists(),
        "est_bloque": Blocage.objects.filter(bloqueur=request.user, bloque=u).exists(),
    })


@client_required
@require_http_methods(["GET", "POST"])
def conversation_creer_groupe(request):
    if request.method == "GET":
        return render(request, "messagerie/creer_groupe.html")

    titre = request.POST.get("titre", "").strip()[:150]
    usernames = request.POST.getlist("participants")  # liste de usernames

    if not titre:
        if request.headers.get("x-requested-with") != "XMLHttpRequest":
            return render(request, "messagerie/creer_groupe.html", {"erreur": "Titre requis."}, status=400)
        return JsonResponse({"error": "Titre requis."}, status=400)
    if len(usernames) < 1 or len(usernames) > 50:
        if request.headers.get("x-requested-with") != "XMLHttpRequest":
            return render(
                request, "messagerie/creer_groupe.html",
                {"erreur": "Sélectionnez entre 1 et 50 participants."}, status=400,
            )
        return JsonResponse({"error": "Sélectionnez entre 1 et 50 participants."}, status=400)

    bloques = _ids_bloques(request.user)
    participants = list(
        Utilisateur.objects.filter(
            username__in=usernames, is_active=True, is_blocked=False
        ).exclude(id=request.user.id).exclude(id__in=bloques)
    )
    if not participants:
        if request.headers.get("x-requested-with") != "XMLHttpRequest":
            return render(
                request, "messagerie/creer_groupe.html",
                {"erreur": "Aucun participant valide."}, status=400,
            )
        return JsonResponse({"error": "Aucun participant valide."}, status=400)

    conv = Conversation.objects.create(
        type=Conversation.TYPE_GROUPE,
        titre=titre,
        createur=request.user,
    )
    ParticipantConversation.objects.create(
        conversation=conv, utilisateur=request.user, est_admin_groupe=True,
    )
    for p in participants:
        ParticipantConversation.objects.create(conversation=conv, utilisateur=p)
        _creer_notif(p, request.user, Notification.TYPE_MESSAGE,
                     f"{request.user.username} vous a ajouté au groupe « {titre} ».",
                     lien=f"/messages/{conv.id}/")

    conv.marquer_activite()
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("conversation_detail", conv_id=conv.id)
    return JsonResponse({"ok": True, "conversation_id": conv.id})


@client_required
@require_http_methods(["POST"])
def groupe_ajouter_participant(request, conv_id):
    conv = _conversation_ou_404(request.user, conv_id)
    if conv.type != Conversation.TYPE_GROUPE:
        return JsonResponse({"error": "Pas un groupe."}, status=400)
    p = _exiger_participant(request.user, conv)
    if not (p.est_admin_groupe or conv.createur_id == request.user.id):
        return JsonResponse({"error": "Réservé aux admins du groupe."}, status=403)

    username = request.POST.get("username", "").strip()
    cible = Utilisateur.objects.filter(username=username, is_active=True, is_blocked=False).first()
    if not cible:
        return JsonResponse({"error": "Utilisateur introuvable."}, status=404)

    _, created = ParticipantConversation.objects.get_or_create(
        conversation=conv, utilisateur=cible,
        defaults={"a_quitte": False},
    )
    if created:
        _creer_notif(cible, request.user, Notification.TYPE_MESSAGE,
                     f"{request.user.username} vous a ajouté au groupe « {conv.titre} ».",
                     lien=f"/messages/{conv.id}/")
    return JsonResponse({"ok": True})


@client_required
@require_http_methods(["POST"])
def groupe_retirer_participant(request, conv_id, username):
    conv = _conversation_ou_404(request.user, conv_id)
    if conv.type != Conversation.TYPE_GROUPE:
        return JsonResponse({"error": "Pas un groupe."}, status=400)
    p = _exiger_participant(request.user, conv)
    if not (p.est_admin_groupe or conv.createur_id == request.user.id):
        return JsonResponse({"error": "Réservé aux admins du groupe."}, status=403)
    if username == request.user.username:
        return JsonResponse({"error": "Utilisez 'quitter le groupe' pour vous-même."}, status=400)

    ParticipantConversation.objects.filter(
        conversation=conv, utilisateur__username=username
    ).update(a_quitte=True)
    return JsonResponse({"ok": True})


@client_required
@require_http_methods(["POST"])
def groupe_quitter(request, conv_id):
    conv = _conversation_ou_404(request.user, conv_id)
    p = _exiger_participant(request.user, conv)
    if conv.type != Conversation.TYPE_GROUPE:
        return JsonResponse({"error": "Cette conversation n’est pas un groupe."}, status=400)
    p.a_quitte = True
    p.save(update_fields=["a_quitte"])
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"ok": True, "conversation_id": conv.pk})
    return redirect("conversations_liste")

@require_http_methods(["GET", "POST"])
@rate_limit(par_ip, max_appels=10, fenetre_sec=600)
def mot_de_passe_oublie(request):
    if request.method == "GET":
        return render(request, "comptes/mot_de_passe_oublie.html")

    identifiant = request.POST.get("identifiant", "").strip()
    err = valider_username_ou_email(identifiant)
    if err:
        return render(request, "comptes/mot_de_passe_oublie.html",
                      {"erreur": err}, status=400)

    # Message générique TOUJOURS (ne pas révéler l'existence du compte — SEC-04)
    message_generique = ("Si un compte correspond à cet identifiant, "
                         "un lien de réinitialisation a été envoyé.")

    q = Utilisateur.objects.filter(username=identifiant) | \
        Utilisateur.objects.filter(email=identifiant.lower())
    user = q.first()

    if user and user.is_active and not user.is_blocked:
        # Invalider les anciens jetons
        PasswordResetToken.objects.filter(utilisateur=user, utilise=False).update(utilise=True)

        token = secrets.token_urlsafe(32)
        PasswordResetToken.objects.create(
            utilisateur=user, token=token,
            date_expiration=timezone.now() + timedelta(minutes=settings.PASSWORD_RESET_TTL_MINUTES),
        )
        lien = request.build_absolute_uri(f"/reinitialiser/{token}/")

        send_mail(
            subject="Réinitialisation de votre mot de passe Brigi+ Chat",
            message=(f"Bonjour {user.username},\n\n"
                     f"Pour réinitialiser votre mot de passe, ouvrez ce lien "
                     f"(valable {settings.PASSWORD_RESET_TTL_MINUTES} minutes) :\n\n"
                     f"{lien}\n\n"
                     f"Si vous n'êtes pas à l'origine de cette demande, ignorez cet e-mail."),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
        )

    return render(request, "comptes/mot_de_passe_oublie.html", {"message": message_generique})


@require_http_methods(["GET", "POST"])
def reinitialiser_mdp(request, token):
    prt = PasswordResetToken.objects.filter(token=token).select_related("utilisateur").first()
    if not prt or not prt.est_valide():
        return render(request, "comptes/reinitialiser_mdp.html",
                      {"erreur": "Lien invalide ou expiré."}, status=400)

    if request.method == "GET":
        return render(request, "comptes/reinitialiser_mdp.html", {"token": token})

    mdp = request.POST.get("password", "")
    mdp2 = request.POST.get("password2", "")

    erreurs = []
    e1 = valider_mot_de_passe(mdp, role="client")
    if e1: erreurs.append(e1)
    e2 = valider_confirmation_mdp(mdp, mdp2)
    if e2: erreurs.append(e2)
    if prt.utilisateur.username.lower() in mdp.lower():
        erreurs.append("Le mot de passe ne doit pas contenir votre nom d'utilisateur.")

    if erreurs:
        return render(request, "comptes/reinitialiser_mdp.html",
                      {"token": token, "erreur": " ".join(erreurs)}, status=400)

    user = prt.utilisateur
    user.set_password(mdp)
    user.save(update_fields=["password_hash"])
    prt.utilise = True
    prt.save(update_fields=["utilise"])

    # Invalider les autres jetons
    PasswordResetToken.objects.filter(utilisateur=user, utilise=False).update(utilise=True)

    return redirect("/connexion/?reset=1")


GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"

SCOPE = "openid email profile"

def _google_configured():
    return bool(settings.GOOGLE_OAUTH.get("client_id") and
                settings.GOOGLE_OAUTH.get("client_secret") and
                settings.GOOGLE_OAUTH.get("redirect_uri"))


@require_http_methods(["GET"])
def google_login(request):
    if not _google_configured():
        return render(request, "comptes/connexion.html",
                      {"erreur": "Connexion Google non configurée."}, status=503)

    state = secrets.token_urlsafe(24)
    request.session["google_oauth_state"] = state

    params = {
        "client_id": settings.GOOGLE_OAUTH["client_id"],
        "redirect_uri": settings.GOOGLE_OAUTH["redirect_uri"],
        "response_type": "code",
        "scope": SCOPE,
        "state": state,
        "access_type": "online",
        "prompt": "select_account",
    }
    return redirect(f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}")


@require_http_methods(["GET"])
def google_callback(request):
    if not _google_configured():
        return render(request, "comptes/connexion.html",
                      {"erreur": "Connexion Google non configurée."}, status=503)

    # 1. Vérifier state (CSRF OAuth)
    state_session = request.session.pop("google_oauth_state", None)
    state_recu = request.GET.get("state")
    if not state_session or state_session != state_recu:
        return render(request, "comptes/connexion.html",
                      {"erreur": "Requête OAuth invalide (state)."}, status=400)

    code = request.GET.get("code")
    if not code:
        return redirect("/connexion/")

    # 2. Échanger code → tokens
    payload = urllib.parse.urlencode({
        "code": code,
        "client_id": settings.GOOGLE_OAUTH["client_id"],
        "client_secret": settings.GOOGLE_OAUTH["client_secret"],
        "redirect_uri": settings.GOOGLE_OAUTH["redirect_uri"],
        "grant_type": "authorization_code",
    }).encode()

    try:
        req = urllib.request.Request(GOOGLE_TOKEN_URL, data=payload,
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=10) as r:
            token_data = json.loads(r.read().decode())
    except Exception:
        return render(request, "comptes/connexion.html",
                      {"erreur": "Échec de la communication avec Google."}, status=502)

    access_token = token_data.get("access_token")
    if not access_token:
        return render(request, "comptes/connexion.html",
                      {"erreur": "Google n'a pas renvoyé de jeton d'accès."}, status=502)

    # 3. Récupérer le profil
    try:
        req = urllib.request.Request(GOOGLE_USERINFO_URL,
                                     headers={"Authorization": f"Bearer {access_token}"})
        with urllib.request.urlopen(req, timeout=10) as r:
            info = json.loads(r.read().decode())
    except Exception:
        return render(request, "comptes/connexion.html",
                      {"erreur": "Impossible de récupérer le profil Google."}, status=502)

    google_id = info.get("sub")
    email = (info.get("email") or "").lower()
    email_verifie = info.get("email_verified") is True
    nom = info.get("name") or email.split("@")[0]

    if not google_id or not email:
        return render(request, "comptes/connexion.html",
                      {"erreur": "Profil Google incomplet."}, status=400)
    if not email_verifie:
        return render(request, "comptes/connexion.html",
                      {"erreur": "Google n'a pas confirmé cette adresse e-mail."}, status=400)

    # 4. Trouver / créer l'utilisateur
    user = Utilisateur.objects.filter(google_id=google_id).first()

    if not user:
        # Lier par e-mail si un compte existe déjà avec ce mail
        user = Utilisateur.objects.filter(email=email).first()
        if user:
            user.google_id = google_id
            user.email_verifie = user.email_verifie or email_verifie
            user.save(update_fields=["google_id", "email_verifie"])
        else:
            # Créer un compte client
            username = _generer_username_depuis(nom, email)
            user = Utilisateur(
                username=username,
                email=email,
                role=Utilisateur.ROLE_CLIENT,
                google_id=google_id,
                email_verifie=email_verifie,
                password_hash="",  # pas de mot de passe local
            )
            user.save()

    if user.is_blocked or not user.is_active:
        return render(request, "comptes/compte_bloque.html", status=403)
    if user.role == Utilisateur.ROLE_ADMIN:
        return render(request, "comptes/connexion.html",
                      {"erreur": "Ce compte est réservé à l'administration. Utilisez la page de connexion dédiée."}, status=403)

    # 5. Ouvrir la session
    request.session.flush()
    request.session["user_id"] = user.id
    request.session.cycle_key()
    user.marquer_en_ligne()
    return redirect("/")


def _generer_username_depuis(nom, email):
    """Crée un username unique à partir du nom ou de l'e-mail."""
    import re
    base = re.sub(r"[^a-zA-Z0-9_]", "", (nom or email.split("@")[0]))[:40] or "user"
    candidat = base
    i = 1
    while Utilisateur.objects.filter(username=candidat).exists():
        candidat = f"{base}{i}"
        i += 1
    return candidat

@client_required
@require_http_methods(["GET", "POST"])
def profil_modifier(request):
    u = request.user
    if request.method == "GET":
        return render(request, "comptes/profil_modifier.html", {"profil": u})
    bio = request.POST.get("bio", "")[:500]
    ville = request.POST.get("ville", "")[:200]
    profession = request.POST.get("profession", "")[:200]
    centres = request.POST.get("centres_interet", "")[:200]
    lien = request.POST.get("lien_externe", "")[:200]

    if lien and not re.match(r"^https?://", lien):
        return JsonResponse({"error": "Lien externe invalide (http/https)."}, status=400)

    u.bio = bio
    u.ville = ville
    u.profession = profession
    u.centres_interet = centres
    u.lien_externe = lien
    champs = ["bio", "ville", "profession", "centres_interet", "lien_externe"]
    u.save(update_fields=champs)
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("profil", username=u.username)
    return JsonResponse({"ok": True, "message": "Profil mis à jour."})


def _annoncer_nouvelle_photo(utilisateur, champ, chemin):
    """Publie la nouvelle photo sur le fil et prévient les amis."""
    nom = "photo de profil" if champ == "photo_profil" else "photo de couverture"
    message = f"a changé sa {nom}."
    publication = Publication.objects.create(auteur=utilisateur, texte=message)
    ImagePublication.objects.create(publication=publication, chemin=chemin)

    # Amis = abonnement dans les deux sens.
    amis = Utilisateur.objects.filter(
        abonnements__suivi=utilisateur,
        abonnes__abonne=utilisateur,
        is_active=True,
        is_blocked=False,
    ).exclude(pk__in=_ids_bloques(utilisateur)).distinct()
    Notification.objects.bulk_create([
        Notification(
            destinataire=ami,
            emetteur=utilisateur,
            type=Notification.TYPE_PUBLICATION,
            message=message,
            lien=f"/publication/{publication.pk}/",
        )
        for ami in amis
    ])


@client_required
@require_http_methods(["POST"])
def profil_photo_modifier(request):
    type_photo = request.POST.get("type")
    champs_photo = {
        "photo_profil": ("photo_profil", "profils"),
        "photo_couverture": ("photo_couverture", "couvertures"),
    }
    if type_photo not in champs_photo:
        return JsonResponse({"error": "Type de photo invalide."}, status=400)

    image = request.FILES.get("image")
    if not image:
        return JsonResponse({"error": "Choisissez une image à envoyer."}, status=400)
    erreur_image = valider_image(image)
    if erreur_image:
        return JsonResponse({"error": erreur_image}, status=400)

    champ, dossier = champs_photo[type_photo]
    chemin = _sauver_image(image, dossier=dossier)
    setattr(request.user, champ, chemin)
    request.user.save(update_fields=[champ])
    _annoncer_nouvelle_photo(request.user, champ, chemin)

    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("profil", username=request.user.username)
    return JsonResponse({"ok": True, "message": "Photo mise à jour."})


PAGE_SIZE = 10


@login_required
def recherche_utilisateurs(request):
    q = request.GET.get("q", "").strip()[:50]
    resultats = Utilisateur.objects.none()
    if q:
        resultats = Utilisateur.objects.filter(
            username__icontains=q, is_active=True, is_blocked=False
        ).exclude(pk=request.user.pk).order_by("username")[:50]
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"results": [{"username": membre.username} for membre in resultats]})
    return render(request, "comptes/recherche.html", {"q": q, "resultats": resultats})


@client_required
@rate_limit(par_utilisateur, max_appels=30, fenetre_sec=60)  # ← 30 au lieu de 4
@require_http_methods(["POST"])
def presence_heartbeat(request):
    request.user.last_seen = timezone.now()
    request.user.is_online = True
    request.user.save(update_fields=["last_seen", "is_online"])
    return JsonResponse({"ok": True})


def _indexer_commentaires(commentaires):
    commentaires_par_parent = {}
    parent_par_commentaire = {}
    supprime_par_commentaire = {}
    for commentaire in commentaires:
        parent_par_commentaire[commentaire.pk] = commentaire.parent_id
        supprime_par_commentaire[commentaire.pk] = commentaire.est_supprime
        if commentaire.parent_id:
            commentaires_par_parent.setdefault(commentaire.parent_id, []).append(commentaire.pk)

    ordre = []
    pile = [
        (commentaire_id, False)
        for commentaire_id, parent_id in parent_par_commentaire.items()
        if parent_id is None
    ]
    while pile:
        commentaire_id, visite = pile.pop()
        if visite:
            ordre.append(commentaire_id)
        else:
            pile.append((commentaire_id, True))
            pile.extend(
                (reponse_id, False)
                for reponse_id in commentaires_par_parent.get(commentaire_id, ())
            )

    visible_par_commentaire = {}
    for commentaire_id in ordre:
        visible_par_commentaire[commentaire_id] = (
            not supprime_par_commentaire[commentaire_id]
            or any(
                visible_par_commentaire.get(reponse_id, False)
                for reponse_id in commentaires_par_parent.get(commentaire_id, ())
            )
        )

    commentaires_visibles = {
        commentaire_id
        for commentaire_id, visible in visible_par_commentaire.items()
        if visible
    }
    reponses_visibles = {
        commentaire_id: sum(
            visible_par_commentaire.get(reponse_id, False)
            for reponse_id in commentaires_par_parent.get(commentaire_id, ())
        )
        for commentaire_id in parent_par_commentaire
    }
    return commentaires_visibles, commentaires_par_parent, parent_par_commentaire, reponses_visibles


@client_required
def fil(request):
    onglet = request.GET.get("onglet", "tous")

    # Utilisateurs bloqués (dans les deux sens) → à exclure du fil
    bloques_ids = set(
        Blocage.objects.filter(bloqueur=request.user).values_list("bloque_id", flat=True)
    ) | set(
        Blocage.objects.filter(bloque=request.user).values_list("bloqueur_id", flat=True)
    )

    amis = Utilisateur.objects.filter(
        abonnements__suivi=request.user,
        abonnes__abonne=request.user,
        role=Utilisateur.ROLE_CLIENT,
        is_active=True,
        is_blocked=False,
    ).exclude(
        pk__in=bloques_ids,
    ).distinct().order_by("username")

    # Récupérer les publications et leurs compteurs
    qs = (
        Publication.objects
        .filter(est_supprimee=False, auteur__is_active=True, auteur__is_blocked=False)
        .exclude(auteur_id__in=bloques_ids)                  # ← ajout
        .select_related("auteur")
        .prefetch_related(
            "images",
            "videos",
            Prefetch(
                "commentaires",
                queryset=Commentaire.objects.select_related("auteur").order_by("date_creation"),
                to_attr="commentaires_fil",
            ),
        )
        .annotate(
            likes_count=Count("likes", distinct=True),
            commentaires_count=Count(
                "commentaires",
                filter=Q(commentaires__est_supprime=False),
                distinct=True,
            )
        )
    )

    # Afficher uniquement les publications des comptes suivis
    if onglet == "abonnements":
        suivis = Abonnement.objects.filter(
            abonne=request.user
        ).values_list("suivi_id", flat=True)
        qs = qs.filter(auteur_id__in=suivis)

    # (déjà filtré plus haut, mais on garde pour clarté)
    qs = qs.filter(auteur__is_active=True, auteur__is_blocked=False)

    # Pagination
    qs = qs.order_by("-date_creation")
    page = Paginator(qs, PAGE_SIZE).get_page(
        request.GET.get("page", 1)
    )

    # Identifier les publications déjà aimées par l'utilisateur
    publication_ids = [
        publication.id for publication in page.object_list
    ]

    publications_aimees = set(
        Like.objects.filter(
            utilisateur=request.user,
            publication_id__in=publication_ids
        ).values_list("publication_id", flat=True)
    )
    reactions_utilisateur = dict(
        Like.objects.filter(
            utilisateur=request.user,
            publication_id__in=publication_ids,
        ).values_list("publication_id", "reaction")
    )
    for publication in page.object_list:
        publication.reaction_utilisateur = reactions_utilisateur.get(publication.id, "")
        commentaires = publication.commentaires_fil
        visibles, _, _, reponses_visibles = _indexer_commentaires(commentaires)
        publication.commentaires_visibles = [
            commentaire
            for commentaire in commentaires
            if commentaire.parent_id is None and commentaire.pk in visibles
        ]
        for commentaire in commentaires:
            commentaire.nb_reponses_visibles = reponses_visibles[commentaire.pk]

    return render(
        request,
        "social/fil.html",
        {
            "page": page,
            "onglet": onglet,
            "publications_aimees": publications_aimees,
            "amis": amis,
        }
    )

@client_required
def publication_detail(request, pk):
    publication = get_object_or_404(
        Publication.objects.select_related("auteur").prefetch_related("images", "videos", "commentaires__auteur"),
        pk=pk, est_supprimee=False, auteur__is_active=True, auteur__is_blocked=False,
    )
    return render(request, "comptes/detail_article.html", {"article": publication})


def _ids_bloques(user):
    return set(
        Blocage.objects.filter(bloqueur=user).values_list("bloque_id", flat=True)
    ) | set(
        Blocage.objects.filter(bloque=user).values_list("bloqueur_id", flat=True)
    )

# ---------- Création publication ----------
@client_required
@require_http_methods(["POST"])
def publication_creer(request):
    texte = request.POST.get("texte", "").strip()
    fichiers = request.FILES.getlist("media")
    if not fichiers:
        fichiers = request.FILES.getlist("images") + request.FILES.getlist("videos")
    images, videos = [], []
    for fichier in fichiers:
        extension = fichier.name.rsplit(".", 1)[-1].lower() if "." in fichier.name else ""
        mime = (fichier.content_type or "").split(";", 1)[0].strip().lower()
        if extension in {"jpg", "jpeg", "png"} or mime.startswith("image/"):
            images.append(fichier)
        elif extension in {"mp4", "m4v", "webm", "mov"} or mime.startswith("video/"):
            videos.append(fichier)
        else:
            return JsonResponse({"error": "Format de fichier non pris en charge."}, status=400)
    autoriser_tel = request.POST.get("autoriser_telechargement") == "on"
    autoriser_rep = request.POST.get("autoriser_republication") == "on"

    err = valider_publication(texte, images, videos)
    if err:
        return JsonResponse({"error": err}, status=400)
    if sum(getattr(f, "size", 0) for f in images) > 8 * 1024 * 1024:
        return JsonResponse({"error": "La taille cumulée des photos ne doit pas dépasser 8 Mo."}, status=400)
    for fichier in images:
        erreur_image = valider_image(fichier)
        if erreur_image:
            return JsonResponse({"error": erreur_image}, status=400)
    if sum(fichier.size for fichier in videos) > 100 * 1024 * 1024:
        return JsonResponse({"error": "La taille cumulée des vidéos ne doit pas dépasser 100 Mo."}, status=400)
    for fichier in videos:
        erreur_video = valider_video_publication(fichier)
        if erreur_video:
            return JsonResponse({"error": erreur_video}, status=400)

    pub = Publication.objects.create(
        auteur=request.user,
        texte=texte,
        autoriser_telechargement=autoriser_tel,
        autoriser_republication=autoriser_rep,
    )
    # (Le stockage disque des images est supposé géré par un helper noyau/images.py)
    for i, f in enumerate(images[:4]):
        chemin = _sauver_image(f, dossier="publications")
        ImagePublication.objects.create(publication=pub, chemin=chemin, ordre=i)
    for i, fichier in enumerate(videos):
        chemin = _sauver_video_publication(fichier)
        VideoPublication.objects.create(
            publication=pub, chemin=chemin,
            mime=(fichier.content_type or "").split(";", 1)[0].strip().lower(),
            taille_octets=fichier.size, ordre=i,
        )

    # Notifier les abonnés de la nouvelle publication (sans notification à soi-même).
    abonnes = Abonnement.objects.filter(suivi=request.user, abonne__is_active=True, abonne__is_blocked=False).select_related("abonne")
    Notification.objects.bulk_create([
        Notification(
            destinataire=relation.abonne, emetteur=request.user,
            type=Notification.TYPE_PUBLICATION,
            message=f"{request.user.username} a publié une nouvelle publication.",
            lien=f"/publication/{pub.id}/",
        )
        for relation in abonnes if relation.abonne_id != request.user.id
    ])

    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("fil")
    return JsonResponse({"ok": True, "publication_id": pub.id})


def _sauver_image(fichier, dossier):
    """Réencode les images validées, redimensionne et génère un nom aléatoire."""
    import os, uuid
    from django.conf import settings
    from PIL import Image
    fichier.seek(0)
    image = Image.open(fichier)
    image_format = image.format
    image.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
    if image_format == "JPEG":
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        extension, mime = ".jpg", "JPEG"
    elif image_format == "PNG":
        if image.mode not in ("RGB", "RGBA", "L"):
            image = image.convert("RGBA")
        extension, mime = ".png", "PNG"
    else:
        raise ValueError("Format d'image non autorisé.")
    nom = f"{uuid.uuid4().hex}{extension}"
    rel = f"{dossier}/{nom}"
    absolu = os.path.join(settings.MEDIA_ROOT, rel)
    os.makedirs(os.path.dirname(absolu), exist_ok=True)
    image.save(absolu, format=mime, optimize=True)
    fichier.seek(0)
    return rel


def _sauver_video_publication(fichier):
    extension = fichier.name.rsplit(".", 1)[-1].lower()
    nom_fichier = f"publications/{uuid.uuid4().hex}.{extension}"
    return default_storage.save(nom_fichier, fichier)

# ---------- Interactions avec les publications ----------
def _notifier_interaction_publication(publication, emetteur, type_, message, lien, destinataires_supplementaires=()):
    destinataire_ids = {publication.auteur_id}
    destinataire_ids.update(
        publication.likes.exclude(utilisateur=emetteur).values_list("utilisateur_id", flat=True)
    )
    destinataire_ids.update(
        publication.commentaires.filter(est_supprime=False)
        .exclude(auteur=emetteur)
        .values_list("auteur_id", flat=True)
    )
    destinataire_ids.update(destinataires_supplementaires)
    destinataire_ids.discard(emetteur.id)

    destinataires = Utilisateur.objects.filter(
        pk__in=destinataire_ids,
        is_active=True,
        is_blocked=False,
    )
    Notification.objects.bulk_create([
        Notification(
            destinataire=destinataire,
            emetteur=emetteur,
            type=type_,
            message=message,
            lien=lien,
        )
        for destinataire in destinataires
    ])


# ---------- Likes ----------
@client_required
@rate_limit(par_ip, max_appels=60, fenetre_sec=60)
@require_http_methods(["POST"])
def publication_liker(request, pk):
    pub = get_object_or_404(Publication, pk=pk)
    reaction = request.POST.get("reaction")
    if reaction:
        if reaction not in dict(Like.REACTION_CHOICES):
            return JsonResponse({"error": "Réaction invalide."}, status=400)
        like, created = Like.objects.get_or_create(
            utilisateur=request.user,
            publication=pub,
            defaults={"reaction": reaction},
        )
        if not created and like.reaction != reaction:
            like.reaction = reaction
            like.save(update_fields=["reaction"])
        aime = True
    else:
        like, created = Like.objects.get_or_create(utilisateur=request.user, publication=pub)
        if not created:
            like.delete()
            aime = False
        else:
            aime = True
    if aime and created:
        _notifier_interaction_publication(
            pub,
            request.user,
            Notification.TYPE_LIKE,
            "a aimé une publication à laquelle vous avez aussi réagi.",
            f"/publication/{pub.id}/",
        )
    total = Like.objects.filter(publication=pub).count()
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("fil")
    return JsonResponse({
        "ok": True,
        "aime": aime,
        "reaction": like.reaction if aime else "",
        "total": total,
        "coeur": total >= 10,
    })


@client_required
@rate_limit(par_ip, max_appels=20, fenetre_sec=60)
@require_http_methods(["POST"])
def publication_partager(request, pk):
    publication = get_object_or_404(Publication, pk=pk, est_supprimee=False)
    if not publication.autoriser_republication:
        return JsonResponse({"error": "L'auteur n'autorise pas le partage de cette publication."}, status=403)

    url = request.build_absolute_uri(reverse("publication_detail", args=[publication.pk]))
    _notifier_interaction_publication(
        publication,
        request.user,
        Notification.TYPE_PARTAGE,
        "a partagé une publication à laquelle vous avez aussi réagi.",
        reverse("publication_detail", args=[publication.pk]),
    )
    return JsonResponse({"ok": True, "url": url})


@client_required
@require_http_methods(["POST"])
def publication_modifier(request, pk):
    publication = get_object_or_404(Publication, pk=pk, est_supprimee=False)
    if publication.auteur_id != request.user.id:
        raise Http404
    texte = request.POST.get("texte", "").strip()
    if len(texte) > 2000 or (not texte and not publication.images.exists()):
        return JsonResponse({"error": "Texte invalide ou publication vide."}, status=400)
    publication.texte = texte
    publication.est_modifiee = True
    publication.save(update_fields=["texte", "est_modifiee", "date_modification"])
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("fil")
    return JsonResponse({"ok": True, "modifiee": True})


@client_required
@require_http_methods(["POST"])
def publication_supprimer_auteur(request, pk):
    publication = get_object_or_404(Publication, pk=pk, est_supprimee=False)
    if publication.auteur_id != request.user.id:
        raise Http404
    publication.est_supprimee = True
    publication.save(update_fields=["est_supprimee"])
    return redirect("fil")


@client_required
def image_telecharger(request, pk, image_id):
    image = get_object_or_404(ImagePublication.objects.select_related("publication"), pk=image_id, publication_id=pk)
    publication = image.publication
    if publication.est_supprimee or not publication.autoriser_telechargement:
        raise Http404
    from pathlib import Path
    media_root = Path(settings.MEDIA_ROOT).resolve()
    chemin = (media_root / image.chemin).resolve()
    if media_root not in chemin.parents or not chemin.is_file():
        raise Http404
    extension = chemin.suffix.lower()
    mime = "image/jpeg" if extension in {".jpg", ".jpeg"} else "image/png"
    return FileResponse(open(chemin, "rb"), as_attachment=True,
                        filename=os.path.basename(image.chemin), content_type=mime)


# ---------- Commentaires ----------
@client_required
@rate_limit(par_ip, max_appels=30, fenetre_sec=60)
@require_http_methods(["POST"])
def commentaire_creer(request, pk):
    pub = get_object_or_404(Publication, pk=pk)
    texte = request.POST.get("texte", "").strip()
    parent_id = request.POST.get("parent_id") or None

    err = valider_commentaire(texte)
    if err:
        return JsonResponse({"error": err}, status=400)

    if Commentaire.objects.filter(publication=pub).count() >= 500:
        return JsonResponse({"error": "Limite de 500 commentaires atteinte."}, status=400)

    parent = None
    if parent_id:
        parent = get_object_or_404(Commentaire, pk=parent_id, publication=pub)

    c = Commentaire.objects.create(
        publication=pub, auteur=request.user, texte=texte, parent=parent
    )

    destinataires_supplementaires = {parent.auteur_id} if parent else set()
    _notifier_interaction_publication(
        pub,
        request.user,
        Notification.TYPE_REPONSE if parent else Notification.TYPE_COMMENTAIRE,
        "a répondu à un commentaire sur une publication à laquelle vous avez aussi réagi."
        if parent else "a commenté une publication à laquelle vous avez aussi réagi.",
        f"/publication/{pub.id}/#c{c.id}",
        destinataires_supplementaires,
    )

    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("fil")
    return JsonResponse({
        "ok": True,
        "id": c.id, "texte": c.texte, "parent_id": c.parent_id,
        "auteur": c.auteur.username, "photo_profil": c.auteur.photo_profil,
        "date": c.date_creation.isoformat(),
        "total": Commentaire.objects.filter(
            publication=pub,
            est_supprime=False,
        ).count(),
    })


@client_required
def commentaires_enfants(request, pk):
    """Renvoie les réponses directes à un commentaire (bouton « Voir plus »)."""
    parent = get_object_or_404(Commentaire, pk=pk)
    commentaires = list(
        Commentaire.objects.filter(publication_id=parent.publication_id)
        .select_related("auteur")
        .order_by("date_creation")
    )
    visibles, _, _, reponses_visibles = _indexer_commentaires(commentaires)
    items = [{
        "id": c.id, "texte": "" if c.est_supprime else c.texte,
        "auteur": c.auteur.username, "photo_profil": c.auteur.photo_profil,
        "date": c.date_creation.isoformat(),
        "nb_enfants": reponses_visibles[c.pk],
        "est_supprime": c.est_supprime,
        "own": c.auteur_id == request.user.id,
    } for c in commentaires
        if c.pk in visibles and c.parent_id == parent.pk]
    return JsonResponse({"items": items})


@client_required
@require_http_methods(["POST"])
def commentaire_supprimer(request, pk):
    commentaire = get_object_or_404(Commentaire, pk=pk)
    if commentaire.auteur_id != request.user.id:
        raise Http404
    publication_id = commentaire.publication_id
    parent_id = commentaire.parent_id
    commentaires = list(
        Commentaire.objects.filter(publication_id=publication_id).order_by("date_creation")
    )
    visibles, commentaires_par_parent, _, _ = _indexer_commentaires(commentaires)
    conserve_pour_reponses = any(
        reponse_id in visibles
        for reponse_id in commentaires_par_parent.get(commentaire.pk, ())
    )
    commentaires_purges = []
    if conserve_pour_reponses:
        commentaire.est_supprime = True
        commentaire.texte = ""
        commentaire.save(update_fields=["est_supprime", "texte"])
    else:
        commentaires_purges.append(commentaire.pk)
        commentaire.delete()

    commentaires = list(
        Commentaire.objects.filter(publication_id=publication_id).order_by("date_creation")
    )
    visibles, _, _, _ = _indexer_commentaires(commentaires)
    commentaire_par_id = {item.pk: item for item in commentaires}
    while parent_id:
        parent = commentaire_par_id.get(parent_id)
        if not parent or not parent.est_supprime or parent.pk in visibles:
            break
        parent_pk = parent.pk
        parent_id = parent.parent_id
        parent.delete()
        commentaires_purges.append(parent_pk)

    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("fil")
    return JsonResponse({
        "ok": True,
        "supprime": True,
        "conserve_pour_reponses": conserve_pour_reponses,
        "commentaires_purges": commentaires_purges,
        "total": Commentaire.objects.filter(
            publication_id=publication_id,
            est_supprime=False,
        ).count(),
    })


# ---------- Abonnements ----------
@client_required
@require_http_methods(["POST"])
def abonner(request, username):
    cible = get_object_or_404(Utilisateur, username=username, is_active=True, is_blocked=False)
    if cible.id == request.user.id:
        return JsonResponse({"error": "Auto-abonnement interdit."}, status=400)
    demande_amitie = request.POST.get("demande_amitie") == "1"
    suit_deja = Abonnement.objects.filter(abonne=cible, suivi=request.user).exists()
    _, created = Abonnement.objects.get_or_create(abonne=request.user, suivi=cible)
    if created and cible.id != request.user.id:
        if demande_amitie and not suit_deja:
            type_notification = Notification.TYPE_AMITIE
            message = "souhaite vous ajouter comme ami."
        elif suit_deja:
            type_notification = Notification.TYPE_ABONNEMENT
            message = "a accepté votre demande d'ami."
            Notification.objects.filter(
                destinataire=request.user,
                emetteur=cible,
                type=Notification.TYPE_AMITIE,
                lu=False,
            ).update(lu=True)
        else:
            type_notification = Notification.TYPE_ABONNEMENT
            message = "s'est abonné à vous."
        Notification.objects.create(
            destinataire=cible, emetteur=request.user,
            type=type_notification,
            message=message,
            lien=f"/profil/{request.user.username}/",
        )
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        if demande_amitie:
            return redirect("amis")
        return redirect("profil", username=cible.username)
    return JsonResponse({"ok": True, "abonne": True})


@client_required
@require_http_methods(["POST"])
def demande_amitie_accepter(request, pk):
    demande = get_object_or_404(
        Notification,
        pk=pk,
        destinataire=request.user,
        type=Notification.TYPE_AMITIE,
    )
    emetteur = demande.emetteur
    if not emetteur or not emetteur.is_active or emetteur.is_blocked:
        raise Http404

    _, created = Abonnement.objects.get_or_create(abonne=request.user, suivi=emetteur)
    demande.lu = True
    demande.save(update_fields=["lu"])
    if created:
        Notification.objects.create(
            destinataire=emetteur,
            emetteur=request.user,
            type=Notification.TYPE_ABONNEMENT,
            message="a accepté votre demande d'ami.",
            lien=f"/profil/{request.user.username}/",
        )
    return redirect("notifications_centre")


@client_required
@require_http_methods(["POST"])
def demande_amitie_refuser(request, pk):
    demande = get_object_or_404(
        Notification,
        pk=pk,
        destinataire=request.user,
        type=Notification.TYPE_AMITIE,
    )
    if demande.emetteur_id:
        Abonnement.objects.filter(
            abonne_id=demande.emetteur_id,
            suivi=request.user,
        ).delete()
    demande.lu = True
    demande.save(update_fields=["lu"])
    return redirect("notifications_centre")


@client_required
@require_http_methods(["POST"])
def desabonner(request, username):
    cible = get_object_or_404(Utilisateur, username=username)
    Abonnement.objects.filter(abonne=request.user, suivi=cible).delete()
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("profil", username=cible.username)
    return JsonResponse({"ok": True, "abonne": False})


@client_required
def relations_utilisateur(request, username, type_relation):
    cible = get_object_or_404(Utilisateur, username=username, is_active=True, is_blocked=False)
    if type_relation == "abonnes":
        relations = Abonnement.objects.filter(suivi=cible, abonne__is_active=True, abonne__is_blocked=False).select_related("abonne").order_by("-date")
        membres = [relation.abonne for relation in relations]
        titre = f"Abonnés de {cible.username}"
    elif type_relation == "abonnements":
        relations = Abonnement.objects.filter(abonne=cible, suivi__is_active=True, suivi__is_blocked=False).select_related("suivi").order_by("-date")
        membres = [relation.suivi for relation in relations]
        titre = f"Abonnements de {cible.username}"
    elif type_relation == "amis":
        membres = Utilisateur.objects.filter(
            abonnements__suivi=cible,
            abonnes__abonne=cible,
            role=Utilisateur.ROLE_CLIENT,
            is_active=True,
            is_blocked=False,
        ).distinct().order_by("username")
        titre = f"Amis de {cible.username}"
    else:
        raise Http404
    return render(request, "comptes/relations.html", {"membres": membres, "titre": titre, "profil": cible})


# ---------- Liste des amis ----------
def amis(request):
    if "q" in request.GET:
        return render(request, "noyau/404.html", status=404)
    return _amis_pour_client(request)


@client_required
def _amis_pour_client(request):
    utilisateurs_qs = Utilisateur.objects.filter(
        role=Utilisateur.ROLE_CLIENT,
        is_active=True,
        is_blocked=False,
    ).exclude(pk=request.user.pk)
    page = Paginator(utilisateurs_qs.order_by("username"), 24).get_page(
        request.GET.get("page", 1)
    )
    utilisateur_ids = [utilisateur.id for utilisateur in page.object_list]
    suivis_ids = set(
        Abonnement.objects.filter(
            abonne=request.user,
            suivi_id__in=utilisateur_ids,
        ).values_list("suivi_id", flat=True)
    )
    abonnes_ids = set(
        Abonnement.objects.filter(
            suivi=request.user,
            abonne_id__in=utilisateur_ids,
        ).values_list("abonne_id", flat=True)
    )
    demandes_amitie = {}
    demandes = Notification.objects.filter(
        destinataire=request.user,
        type=Notification.TYPE_AMITIE,
        emetteur_id__in=abonnes_ids,
    ).exclude(
        emetteur_id__in=suivis_ids,
    ).order_by("-date")
    for demande in demandes:
        demandes_amitie.setdefault(demande.emetteur_id, demande.id)
    for utilisateur in page.object_list:
        utilisateur.demande_amitie_id = demandes_amitie.get(utilisateur.id)

    return render(
        request,
        "comptes/amis.html",
        {
            "page": page,
            "amis_ids": suivis_ids & abonnes_ids,
            "suivis_ids": suivis_ids,
            "abonnes_ids": abonnes_ids,
            "demandes_amitie": demandes_amitie,
        }
    )


@client_required
def reels(request):
    """Fil unique : Reels + vidéos des publications, amis ou non."""
    exclus = _ids_bloques(request.user)

    reels_qs = Reel.objects.filter(
        est_actif=True, auteur__is_active=True, auteur__is_blocked=False,
    ).exclude(auteur_id__in=exclus)
    videos_qs = VideoPublication.objects.filter(
        publication__est_supprimee=False,
        publication__auteur__is_active=True,
        publication__auteur__is_blocked=False,
    ).exclude(publication__auteur_id__in=exclus)

    # On trie d'abord des références légères, puis on charge la page demandée.
    references = [(date, "reel", pk) for pk, date in reels_qs.values_list("pk", "date_creation")]
    references += [
        (date, "pub", pk)
        for pk, date in videos_qs.values_list("pk", "publication__date_creation")
    ]
    references.sort(reverse=True)
    page = Paginator(references, 10).get_page(request.GET.get("page", 1))

    reels_page = reels_qs.select_related("auteur").in_bulk(
        [pk for _, genre, pk in page.object_list if genre == "reel"])
    videos_page = videos_qs.select_related("publication__auteur").in_bulk(
        [pk for _, genre, pk in page.object_list if genre == "pub"])

    elements = []
    for _, genre, pk in page.object_list:
        if genre == "reel":
            objet = reels_page.get(pk)
            if not objet:
                continue
            source, video = objet, objet.video
            commentaires = CommentaireReel.objects.filter(reel=objet)
            likes = LikeReel.objects.filter(reel=objet)
            cle = str(objet.pk)
            url_like = reverse("reel_liker", args=[objet.pk])
            url_commenter = reverse("reel_commenter", args=[objet.pk])
            route_supprimer = "reel_commentaire_supprimer"
        else:
            objet = videos_page.get(pk)
            if not objet:
                continue
            source, video = objet.publication, objet.chemin
            commentaires = Commentaire.objects.filter(publication=source)
            likes = Like.objects.filter(publication=source)
            cle = f"p{objet.pk}"
            url_like = reverse("publication_liker", args=[source.pk])
            url_commenter = reverse("commentaire_creer", args=[source.pk])
            route_supprimer = "commentaire_supprimer"

        commentaires = list(commentaires.select_related("auteur").order_by("date_creation"))
        visibles = _indexer_commentaires(commentaires)[0]
        par_id = {c.pk: c for c in commentaires}
        principaux = []
        for c in commentaires:
            c.reponses_affichees = []
        for c in commentaires:
            if c.pk not in visibles:
                continue
            parent = par_id.get(c.parent_id)
            (parent.reponses_affichees if parent else principaux).append(c)

        elements.append(SimpleNamespace(
            id=cle,
            auteur=source.auteur,
            auteur_id=source.auteur_id,
            video=video,
            texte=source.texte,
            date_creation=source.date_creation,
            aime=likes.filter(utilisateur=request.user).exists(),
            nb_likes=likes.count(),
            nb_commentaires=sum(not c.est_supprime for c in commentaires),
            commentaires_principaux=principaux,
            url_like=url_like,
            url_commenter=url_commenter,
            route_supprimer=route_supprimer,
        ))

    page.object_list = elements
    reels_suivis = set(Abonnement.objects.filter(
        abonne=request.user,
        suivi_id__in={e.auteur_id for e in elements},
    ).values_list("suivi_id", flat=True))

    reponse = render(request, "comptes/reels.html", {
        "reels": page, "reels_suivis": reels_suivis,
    })
    # Mémorise la dernière visite pour compter ensuite les nouveaux Reels.
    reponse.set_cookie(
        f"reels_vus_{request.user.id}", timezone.now().isoformat(),
        max_age=365 * 24 * 3600, httponly=True, samesite="Lax",
    )
    return reponse


@client_required
def reels_nouveaux_count(request):
    """Reels et vidéos publiés par les autres depuis la dernière visite."""
    try:
        depuis = parse_datetime(request.COOKIES.get(f"reels_vus_{request.user.id}", ""))
    except ValueError:
        depuis = None
    if not depuis or timezone.is_naive(depuis):
        depuis = timezone.now() - timedelta(days=7)  # jamais visité : 7 derniers jours

    exclus = set(_ids_bloques(request.user)) | {request.user.id}
    n = Reel.objects.filter(
        est_actif=True, auteur__is_active=True, auteur__is_blocked=False,
        date_creation__gt=depuis,
    ).exclude(auteur_id__in=exclus).count()
    n += VideoPublication.objects.filter(
        publication__est_supprimee=False,
        publication__auteur__is_active=True,
        publication__auteur__is_blocked=False,
        publication__date_creation__gt=depuis,
    ).exclude(publication__auteur_id__in=exclus).count()
    return JsonResponse({"count": n})

@client_required
@require_http_methods(["GET", "POST"])
def reel_creer(request):

    if request.method == "GET":
        return redirect("reels")

    video = request.FILES.get("video")
    texte = request.POST.get("texte", "").strip()

    # Vérifier la présence de la vidéo
    if not video:
        return JsonResponse({
            "ok": False,
            "message": "Veuillez sélectionner une vidéo."
        }, status=400)

    # Vérifier l'extension
    extensions_autorisees = {"mp4", "webm", "mov"}

    extension = (
        video.name.rsplit(".", 1)[-1].lower()
        if "." in video.name else ""
    )

    if extension not in extensions_autorisees:
        return JsonResponse({
            "ok": False,
            "message": "Format non autorisé. Utilisez MP4, WebM ou MOV."
        }, status=400)

    # Vérifier la taille : 100 Mo maximum
    if video.size > 100 * 1024 * 1024:
        return JsonResponse({
            "ok": False,
            "message": "La vidéo ne doit pas dépasser 100 Mo."
        }, status=400)

    # Vérifier le type MIME déclaré
    types_autorises = {
        "video/mp4",
        "video/webm",
        "video/quicktime",
        "video/x-m4v",
    }

    if video.content_type not in types_autorises:
        return JsonResponse({
            "ok": False,
            "message": "Le type de fichier vidéo n'est pas accepté."
        }, status=400)

    # Enregistrer la vidéo
    nom_fichier = f"reels/{uuid.uuid4().hex}.{extension}"

    chemin = default_storage.save(nom_fichier, video)

    # Créer le Reel dans la base de données
    Reel.objects.create(
        auteur=request.user,
        video=chemin,
        texte=texte,
    )

    # Redirection selon la page d'origine
    if request.POST.get("origine") == "accueil":
        return redirect("fil")

    return redirect("reels")

def accueil_public(request):
    if request.session.get("admin_authenticated"):
        return redirect("admin_dashboard")
    if request.session.get("user_id"):
        return redirect("fil")

    return render(request, "comptes/accueil_public.html")

@client_required
@require_http_methods(["POST"])
def reel_liker(request, pk):

    reel = get_object_or_404(
        Reel,
        pk=pk,
        est_actif=True
    )

    like, cree = LikeReel.objects.get_or_create(
        reel=reel,
        utilisateur=request.user
    )

    if not cree:
        like.delete()
        aime = False
    else:
        aime = True

    nombre_likes = LikeReel.objects.filter(
        reel=reel
    ).count()

    return JsonResponse({
        "ok": True,
        "aime": aime,
        "nombre_likes": nombre_likes,
    })
  
@client_required
@require_http_methods(["POST"])
def reel_commenter(request, pk):

    reel = get_object_or_404(
        Reel,
        pk=pk,
        est_actif=True
    )

    texte = request.POST.get("texte", "").strip()

    if not texte:
        return JsonResponse({
            "ok": False,
            "message": "Le commentaire ne peut pas être vide."
        }, status=400)

    if len(texte) > 1000:
        return JsonResponse({
            "ok": False,
            "message": "Le commentaire ne doit pas dépasser 1000 caractères."
        }, status=400)

    parent = None
    parent_id = request.POST.get("parent_id")
    if parent_id:
        parent = get_object_or_404(
            CommentaireReel,
            pk=parent_id,
            reel=reel,
            est_supprime=False,
        )

    commentaire = CommentaireReel.objects.create(
        reel=reel,
        auteur=request.user,
        texte=texte,
        parent=parent,
    )

    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({
            "ok": True,
            "id": commentaire.id,
            "auteur": request.user.username,
            "texte": commentaire.texte,
            "parent_id": commentaire.parent_id,
            "reel_id": reel.id,
            "own": True,
            "photo_profil": f"{settings.MEDIA_URL}{request.user.photo_profil}" if request.user.photo_profil else "",
            "total": reel.commentaires.filter(est_supprime=False).count(),
        })
    return redirect(f"/reels/#reel-{reel.id}")


@client_required
@require_http_methods(["POST"])
def reel_commentaire_supprimer(request, pk):
    commentaire = get_object_or_404(
        CommentaireReel.objects.select_related("reel", "parent"),
        pk=pk,
        reel__est_actif=True,
    )
    if commentaire.auteur_id != request.user.id:
        raise Http404

    reel_id = commentaire.reel_id
    parent = commentaire.parent
    parent_id = commentaire.parent_id
    conserve_pour_reponses = commentaire.reponses.filter(est_supprime=False).exists()
    commentaires_purges = []
    if conserve_pour_reponses:
        commentaire.est_supprime = True
        commentaire.texte = ""
        commentaire.save(update_fields=["est_supprime", "texte"])
    else:
        commentaires_purges.append(commentaire.pk)
        commentaire.delete()
        while parent and parent.est_supprime and not parent.reponses.filter(est_supprime=False).exists():
            commentaires_purges.append(parent.pk)
            ancestor = parent.parent
            parent.delete()
            parent = ancestor

    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect(f"/reels/#{reel_id}")

    return JsonResponse({
        "ok": True,
        "id": pk,
        "parent_id": parent_id,
        "conserve_pour_reponses": conserve_pour_reponses,
        "commentaires_purges": commentaires_purges,
        "total": CommentaireReel.objects.filter(
            reel_id=reel_id,
            est_supprime=False,
        ).count(),
    })

# ---------- Stories ----------
@client_required
def stories_actives(request):
    suivis = Abonnement.objects.filter(abonne=request.user).values_list("suivi_id", flat=True)
    ids = list(suivis) + [request.user.id]
    now = timezone.now()
    qs = Story.objects.filter(
        auteur_id__in=ids,
        date_expiration__gt=now,
        auteur__is_active=True,
        auteur__is_blocked=False,
    ).select_related("auteur").annotate(
        nb_vues=Count("vues", distinct=True),
    ).prefetch_related(
        Prefetch(
            "vues",
            queryset=VueStory.objects.filter(utilisateur=request.user),
            to_attr="vues_par_utilisateur",
        )
    ).order_by("-date_creation")
    data = [{
        "id": s.id, "auteur": s.auteur.username, "chemin": s.chemin_image,
        "auteur_id": s.auteur_id,
        "photo_profil": s.auteur.photo_profil,
        "legende": s.legende,
        "date_creation": s.date_creation.isoformat(),
        "vue": bool(s.vues_par_utilisateur),
        "view_count": s.nb_vues if s.auteur_id == request.user.id else None,
    } for s in qs]
    return JsonResponse({"stories": data})


@client_required
@require_http_methods(["POST"])
def story_marquer_vue(request, pk):
    story = get_object_or_404(Story, pk=pk, date_expiration__gt=timezone.now())
    if story.auteur_id != request.user.id and not Abonnement.objects.filter(
        abonne=request.user,
        suivi=story.auteur,
    ).exists():
        raise Http404
    if story.auteur_id != request.user.id:
        VueStory.objects.get_or_create(story=story, utilisateur=request.user)
    return JsonResponse({"ok": True})


@client_required
@rate_limit(par_ip, max_appels=30, fenetre_sec=60)
@require_http_methods(["POST"])
def story_repondre(request, pk):
    story = get_object_or_404(
        Story.objects.select_related("auteur"),
        pk=pk,
        date_expiration__gt=timezone.now(),
        auteur__is_active=True,
        auteur__is_blocked=False,
    )
    if story.auteur_id == request.user.id:
        return JsonResponse({"error": "Vous ne pouvez pas répondre à votre propre story."}, status=400)
    if not Abonnement.objects.filter(abonne=request.user, suivi=story.auteur).exists():
        raise Http404
    if Blocage.objects.filter(
        Q(bloqueur=request.user, bloque=story.auteur)
        | Q(bloqueur=story.auteur, bloque=request.user)
    ).exists():
        raise Http404
    extension = os.path.splitext(story.chemin_image)[1].lower()
    mime = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
    }.get(extension)
    if not mime or not default_storage.exists(story.chemin_image):
        raise Http404

    texte = request.POST.get("texte", "").strip()
    reaction = request.POST.get("reaction", "").strip()
    reactions_autorisees = {"👍", "❤️", "🥰", "😂", "😮", "😢", "😡"}
    if reaction and (texte or reaction not in reactions_autorisees):
        return JsonResponse({"error": "Réaction invalide."}, status=400)
    contenu = reaction or texte
    if not contenu:
        return JsonResponse({"error": "Écrivez un message ou choisissez une réaction."}, status=400)
    erreur = valider_message_texte(contenu)
    if erreur:
        return JsonResponse({"error": erreur}, status=400)

    conversations = Conversation.objects.filter(type=Conversation.TYPE_PRIVE)
    conversations = conversations.filter(
        participants_lies__utilisateur=request.user,
        participants_lies__a_quitte=False,
    ).filter(
        participants_lies__utilisateur=story.auteur,
        participants_lies__a_quitte=False,
    )
    conversation = conversations.distinct().first()
    if conversation is None:
        conversation = Conversation.objects.create(
            type=Conversation.TYPE_PRIVE,
            createur=request.user,
        )
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=request.user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=story.auteur)

    message = Message.objects.create(
        conversation=conversation,
        expediteur=request.user,
        type=Message.TYPE_TEXTE,
        contenu=contenu,
    )
    PieceJointe.objects.create(
        message=message,
        chemin=story.chemin_image,
        nom_original=f"Story de {story.auteur.username}{extension}",
        mime=mime,
        taille_octets=default_storage.size(story.chemin_image),
    )
    conversation.marquer_activite()
    notification = (
        f"{request.user.username} a réagi à votre story avec {reaction}."
        if reaction
        else f"{request.user.username} vous a répondu depuis votre story."
    )
    _creer_notif(
        story.auteur,
        request.user,
        Notification.TYPE_MESSAGE,
        notification,
        lien=reverse("conversation_detail", args=[conversation.pk]),
    )
    return JsonResponse({
        "ok": True,
        "conversation_id": conversation.pk,
        "message_id": message.pk,
        "reaction": reaction,
    })


@client_required
@rate_limit(par_ip, max_appels=10, fenetre_sec=3600)
@require_http_methods(["POST"])
def story_creer(request):
    images = request.FILES.getlist("image")
    if not images:
        return JsonResponse({"error": "Image requise."}, status=400)
    if len(images) > 10:
        return JsonResponse({"error": "10 photos au maximum à la fois."}, status=400)
    # Tout vérifier avant d'enregistrer : aucune story n'est créée si une photo est refusée.
    for img in images:
        erreur_image = valider_image(img)
        if erreur_image:
            return JsonResponse({"error": f"{img.name} : {erreur_image}"}, status=400)
    legende = request.POST.get("legende", "")[:200]
    stories = []
    for img in images:
        chemin = _sauver_image(img, dossier="stories")
        stories.append(Story.objects.create(
            auteur=request.user, chemin_image=chemin, legende=legende,
            date_expiration=timezone.now() + timedelta(hours=24),
        ))
    return JsonResponse({"ok": True, "story_id": stories[0].id})


# ---------- Signalements ----------
@client_required
@require_http_methods(["POST"])
def signaler(request):
    pub_id = request.POST.get("publication_id") or None
    comm_id = request.POST.get("commentaire_id") or None
    profil_id = request.POST.get("profil_id") or None
    motif = request.POST.get("motif", "").strip()
    precision = request.POST.get("precision", "").strip()[:500]
    cibles = [value for value in (pub_id, comm_id, profil_id) if value]
    motifs_autorises = {value for value, _ in Signalement.MOTIF_CHOICES}
    if len(cibles) != 1 or motif not in motifs_autorises:
        return JsonResponse({"error": "Choisissez un seul contenu et un motif valide."}, status=400)
    try:
        if pub_id:
            cible = get_object_or_404(Publication, pk=int(pub_id), est_supprimee=False)
            if cible.auteur_id == request.user.id:
                return JsonResponse({"error": "Vous ne pouvez pas signaler votre propre publication."}, status=400)
        elif comm_id:
            cible = get_object_or_404(Commentaire, pk=int(comm_id))
            if cible.auteur_id == request.user.id:
                return JsonResponse({"error": "Vous ne pouvez pas signaler votre propre commentaire."}, status=400)
        else:
            cible = get_object_or_404(Utilisateur, pk=int(profil_id), is_active=True, is_blocked=False)
            if cible.pk == request.user.id:
                return JsonResponse({"error": "Vous ne pouvez pas signaler votre propre profil."}, status=400)
    except (TypeError, ValueError):
        return JsonResponse({"error": "Identifiant de contenu invalide."}, status=400)
    try:
        Signalement.objects.create(
            signaleur=request.user, publication_id=pub_id, commentaire_id=comm_id,
            profil_id=profil_id, motif=motif, precision=precision,
        )
    except IntegrityError:
        return JsonResponse({"error": "Vous avez déjà signalé ce contenu."}, status=409)
    return JsonResponse({"ok": True})

@client_required
def centre(request):
    qs = Notification.objects.filter(destinataire=request.user).select_related("emetteur").order_by("-date")
    nb_non_lues = qs.filter(lu=False).count()
    filtre = "non_lus" if request.GET.get("filtre") == "non_lus" else "tout"
    if filtre == "non_lus":
        qs = qs.filter(lu=False)
    page = Paginator(qs, 20).get_page(request.GET.get("page", 1))
    # Regroupe les likes reçus pour une même publication le même jour.
    grouped = []
    like_groups = {}
    for notification in page.object_list:
        if notification.type == Notification.TYPE_LIKE and notification.lien:
            key = (notification.lien, notification.date.date(), notification.lu)
            if key in like_groups:
                like_groups[key].append(notification)
                continue
            like_groups[key] = [notification]
        grouped.append(notification)
    for notification in grouped:
        notification.ids_groupe = [notification.pk]
    for group in like_groups.values():
        group[0].ids_groupe = [item.pk for item in group]
        if len(group) > 1:
            first = group[0]
            names = [item.emetteur.username for item in group if item.emetteur]
            if len(names) == 2:
                first.message = f"{names[0]} et {names[1]} aiment votre publication."
            elif len(names) > 2:
                first.message = f"{names[0]}, {names[1]} et {len(names)-2} autres personnes aiment votre publication."
    demandeur_ids = {
        notification.emetteur_id
        for notification in grouped
        if notification.type == Notification.TYPE_AMITIE and notification.emetteur_id
    }
    demandes_recues = set(
        Abonnement.objects.filter(
            abonne_id__in=demandeur_ids,
            suivi=request.user,
        ).values_list("abonne_id", flat=True)
    )
    demandes_acceptees = set(
        Abonnement.objects.filter(
            abonne=request.user,
            suivi_id__in=demandeur_ids,
        ).values_list("suivi_id", flat=True)
    )
    for notification in grouped:
        notification.demande_en_attente = (
            notification.type == Notification.TYPE_AMITIE
            and notification.emetteur_id in demandes_recues
            and notification.emetteur_id not in demandes_acceptees
        )
        notification.url_safe = notification.lien if notification.lien.startswith("/") else reverse("fil")
    page.object_list = grouped
    return render(request, "notifications/centre.html", {
        "page": page, "filtre": filtre, "nb_non_lues": nb_non_lues,
    })


@client_required
def non_lues_count(request):
    n = Notification.objects.filter(destinataire=request.user, lu=False).count()
    return JsonResponse({"count": n})


@client_required
@require_http_methods(["POST"])
def marquer_lu(request, pk):
    # "ids" contient toutes les notifications d'une ligne regroupée.
    ids = [int(i) for i in request.POST.getlist("ids") if i.isdigit()]
    Notification.objects.filter(destinataire=request.user, pk__in=ids + [pk]).update(lu=True)
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("notifications_centre")
    return JsonResponse({"ok": True})


@client_required
@require_http_methods(["POST"])
def notification_supprimer(request, pk):
    # "ids" contient toutes les notifications d'une ligne regroupée (plusieurs « J'aime »).
    ids = [int(i) for i in request.POST.getlist("ids") if i.isdigit()]
    Notification.objects.filter(destinataire=request.user, pk__in=ids + [pk]).delete()
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("notifications_centre")
    return JsonResponse({"ok": True})


@client_required
@require_http_methods(["POST"])
def tout_marquer_lu(request):
    Notification.objects.filter(destinataire=request.user, lu=False).update(lu=True)
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("notifications_centre")
    return JsonResponse({"ok": True})

PAGE_SIZE = 30
VOCAL_MAX_OCTETS = 5 * 1024 * 1024
MIME_VOCAL_AUTORISES = {
    "audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav",
}
APPEL_SONNERIE_SECONDES = 45
APPEL_POLL_INTERVALLE = 2  # s
TYPES_MESSAGE_MODIFIABLES = {
    Message.TYPE_TEXTE, Message.TYPE_IMAGE, Message.TYPE_FICHIER,
}


def _conversation_ou_404(user, conv_id):
    conv = Conversation.objects.filter(
        pk=conv_id, participants_lies__utilisateur=user, participants_lies__a_quitte=False
    ).distinct().first()
    if not conv:
        raise Http404
    return conv


def _participant(user, conv):
    return ParticipantConversation.objects.filter(conversation=conv, utilisateur=user).first()


def _message_masque_pour(message, user):
    return PreferenceMessage.objects.filter(
        message=message, utilisateur=user, est_supprime_personnel=True
    ).exists()


def _exiger_participant(user, conv):
    p = _participant(user, conv)
    if not p or p.a_quitte:
        raise Http404
    return p


def _creer_notif(dest, emet, type_, msg, lien=""):
    if dest and dest.id != emet.id:
        Notification.objects.create(
            destinataire=dest, emetteur=emet, type=type_, message=msg, lien=lien,
        )


def _reference_message(request, conversation):
    valeur = (request.POST.get("reply_to") or "").strip()
    if not valeur:
        return None, None
    try:
        message_id = int(valeur)
    except ValueError:
        return None, "Le message auquel répondre est invalide."
    reference = conversation.messages.filter(
        pk=message_id, est_supprime=False
    ).exclude(
        preferences__utilisateur=request.user,
        preferences__est_supprime_personnel=True,
    ).select_related("expediteur").first()
    if not reference:
        return None, "Le message auquel répondre n'existe plus dans cette conversation."
    return reference, None


def _resume_message(message):
    if message.contenu.strip():
        return message.contenu.strip()[:200]
    if message.type == Message.TYPE_VOCAL:
        return "Message vocal"
    if message.type == Message.TYPE_IMAGE:
        return "Image"
    if message.type == Message.TYPE_FICHIER:
        return "Pièce jointe"
    return "Message"


def _sauver_audio(fichier, user_id):
    """Enregistre le fichier vocal sur disque. Retourne (chemin_relatif, taille)."""
    ext_map = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mp4": ".m4a",
               "audio/mpeg": ".mp3", "audio/wav": ".wav"}
    mime = (fichier.content_type or "").split(";", 1)[0].strip().lower()
    ext = ext_map.get(mime, ".webm")
    rel = f"voice/{user_id}/{uuid.uuid4().hex}{ext}"
    absolu = os.path.join(settings.MEDIA_ROOT, rel)
    os.makedirs(os.path.dirname(absolu), exist_ok=True)
    taille = 0
    with open(absolu, "wb") as out:
        for chunk in fichier.chunks():
            taille += len(chunk)
            out.write(chunk)
    return rel, taille

@client_required
def parametres(request):
    return render(request, "comptes/parametres.html")


@client_required
@require_http_methods(["POST"])
def changer_mot_de_passe(request):
    actuel = request.POST.get("actuel", "")
    nouveau = request.POST.get("nouveau", "")
    nouveau2 = request.POST.get("nouveau2", "")

    u = request.user
    if not u.check_password(actuel):
        return JsonResponse({"error": "Mot de passe actuel incorrect."}, status=400)
    err = valider_mot_de_passe(nouveau, role="client")
    if err:
        return JsonResponse({"error": err}, status=400)
    if nouveau != nouveau2:
        return JsonResponse({"error": "Les mots de passe ne correspondent pas."}, status=400)

    u.set_password(nouveau)
    u.save(update_fields=["password_hash"])
    AuditLog.objects.create(auteur=u, action="changer_mdp",
                            cible_type="utilisateur", cible_id=str(u.id), ip=_ip(request))
    return JsonResponse({"ok": True})


@client_required
def mes_sessions(request):
    # Django stocke les sessions en base (Session table). On liste les sessions
    # liées à l'utilisateur via l'API interne.
    from django.contrib.sessions.models import Session
    from django.utils import timezone as tz
    sessions = []
    for s in Session.objects.filter(expire_date__gt=tz.now()):
        data = s.get_decoded()
        if data.get("user_id") == request.user.id:
            sessions.append({
                "session_key": s.session_key,
                "expire_date": s.expire_date,
                "current": s.session_key == request.session.session_key,
            })
    return render(request, "comptes/sessions.html", {"sessions": sessions})


@client_required
@require_http_methods(["POST"])
def deconnecter_session(request, session_key):
    from django.contrib.sessions.models import Session
    session = get_object_or_404(Session, session_key=session_key)
    if session.get_decoded().get("user_id") != request.user.id:
        return JsonResponse({"error": "Cette session ne vous appartient pas."}, status=403)
    if session_key == request.session.session_key:
        return JsonResponse({"error": "Vous ne pouvez pas déconnecter la session actuelle ici."}, status=400)
    session.delete()
    return JsonResponse({"ok": True})


@client_required
@require_http_methods(["POST"])
def supprimer_compte(request):
    u = request.user
    confirmation = request.POST.get("confirmation", "")
    if confirmation != u.username:
        return JsonResponse({"error": "Tapez votre nom d'utilisateur pour confirmer."}, status=400)
    AuditLog.objects.create(auteur=u, action="supprimer_compte_self",
                            cible_type="utilisateur", cible_id=str(u.id), ip=_ip(request))
    request.session.flush()
    u.delete()
    return JsonResponse({"ok": True})

@client_required
def conversations_liste(request):
    archivees = request.GET.get("archives") == "1"
    convs = _conversations_pour_utilisateur(request.user, archivees=archivees)
    return render(request, "messagerie/liste.html", {
        "conversations": convs,
        "archivees": archivees,
    })


def _conversations_pour_utilisateur(utilisateur, archivees=False):
    convs = Conversation.objects.filter(
        participants_lies__utilisateur=utilisateur,
        participants_lies__a_quitte=False,
        participants_lies__est_supprimee=False,
        participants_lies__est_archivee=archivees,
    ).distinct().order_by("-participants_lies__est_epinglee", "-date_derniere_activite")
    for conv in convs:
        participation = _participant(utilisateur, conv)
        conv.est_archivee = participation.est_archivee
        conv.est_epinglee = participation.est_epinglee
        conv.autre = conv.participants.exclude(pk=utilisateur.pk).first()
        if conv.type == Conversation.TYPE_GROUPE:
            conv.nom_affiche = conv.titre or "Groupe sans titre"
        else:
            conv.nom_affiche = conv.autre.username if conv.autre else "(utilisateur supprimé)"
        visibles = conv.messages.filter(est_supprime=False).exclude(
            preferences__utilisateur=utilisateur,
            preferences__est_supprime_personnel=True,
        )
        conv.dernier_message = visibles.select_related("expediteur").order_by("-date_envoi").first()
        non_lus = visibles.exclude(expediteur=utilisateur)
        if participation and participation.dernier_message_lu_id:
            non_lus = non_lus.filter(pk__gt=participation.dernier_message_lu_id)
        conv.nb_non_lus = non_lus.count()
    return convs


@client_required
def conversations_non_lus(request):
    """Nombre de nouveaux messages et dernier message de chaque conversation."""
    convs = _conversations_pour_utilisateur(
        request.user, archivees=request.GET.get("archives") == "1"
    )
    return JsonResponse({"conversations": [{
        "id": conv.pk,
        "n": conv.nb_non_lus,
        "apercu": (conv.dernier_message.contenu or "Pièce jointe") if conv.dernier_message else "",
    } for conv in convs]})


@client_required
@require_http_methods(["POST"])
def conversation_action(request, conv_id):
    conv = _conversation_ou_404(request.user, conv_id)
    participation = _exiger_participant(request.user, conv)
    action = request.POST.get("action")

    if action == "delete":
        participation.est_supprimee = True
        participation.est_archivee = False
        participation.est_epinglee = False
    elif action == "archive":
        participation.est_archivee = True
    elif action == "unarchive":
        participation.est_archivee = False
    elif action == "pin":
        participation.est_epinglee = True
    elif action == "unpin":
        participation.est_epinglee = False
    else:
        return JsonResponse({"error": "Action de conversation invalide."}, status=400)

    participation.save(update_fields=["est_supprimee", "est_archivee", "est_epinglee"])
    return JsonResponse({
        "ok": True,
        "archivees": participation.est_archivee,
        "supprimee": participation.est_supprimee,
        "epinglee": participation.est_epinglee,
    })


@client_required
@require_http_methods(["POST"])
def message_action(request, conv_id, message_id):
    conv = _conversation_ou_404(request.user, conv_id)
    _exiger_participant(request.user, conv)
    message = get_object_or_404(
        Message.objects.filter(conversation=conv, est_supprime=False),
        pk=message_id,
    )
    action = request.POST.get("action")
    if action not in {"delete", "delete_everyone", "pin", "unpin"}:
        return JsonResponse({"error": "Action de message invalide."}, status=400)
    if action == "delete_everyone" and message.expediteur_id != request.user.id:
        return JsonResponse(
            {"error": "Seul l’auteur peut supprimer son message pour tout le monde."},
            status=403,
        )
    if action == "delete_everyone":
        message.est_supprime = True
        message.date_modification = timezone.now()
        message.save(update_fields=["est_supprime", "date_modification"])
        return JsonResponse({"ok": True, "supprime_pour_tous": True})

    preference, _ = PreferenceMessage.objects.get_or_create(
        message=message,
        utilisateur=request.user,
    )

    if action == "delete":
        preference.est_supprime_personnel = True
    elif action == "pin":
        preference.est_epingle = True
    else:
        preference.est_epingle = False

    preference.save(update_fields=["est_supprime_personnel", "est_epingle", "modifie_le"])
    return JsonResponse({
        "ok": True,
        "supprime_personnel": preference.est_supprime_personnel,
        "epingle": preference.est_epingle,
    })


@client_required
def conversation_detail(request, conv_id):
    conv = _conversation_ou_404(request.user, conv_id)
    participation = _exiger_participant(request.user, conv)
    conv.est_archivee = participation.est_archivee
    conv.est_epinglee = participation.est_epinglee
    msgs = conv.messages.filter(est_supprime=False).exclude(
        preferences__utilisateur=request.user,
        preferences__est_supprime_personnel=True,
    ).select_related(
        "expediteur", "vocal", "reponse_a__expediteur", "transfere_de__expediteur"
    ).prefetch_related(
        "pieces_jointes", "reponse_a__pieces_jointes",
        Prefetch(
            "preferences",
            queryset=PreferenceMessage.objects.filter(utilisateur=request.user),
            to_attr="preferences_utilisateur",
        ),
    ).order_by("date_envoi")
    page = Paginator(msgs, PAGE_SIZE).get_page(request.GET.get("page", 1))
    autre = conv.participants.exclude(pk=request.user.pk).first()
    preference_fond, _ = PreferenceConversation.objects.get_or_create(
        conversation=conv,
        utilisateur=request.user,
    )
    # Ouvrir la conversation marque tous ses messages comme lus.
    dernier_id = conv.messages.aggregate(Max("id"))["id__max"]
    if dernier_id and dernier_id != participation.dernier_message_lu_id:
        participation.dernier_message_lu_id = dernier_id
        participation.save(update_fields=["dernier_message_lu_id"])
    user_conversations = _conversations_pour_utilisateur(
        request.user, archivees=participation.est_archivee
    )
    conversations_transfert = [item for item in user_conversations if item.pk != conv.pk]
    message_ids_epingles = set(
        PreferenceMessage.objects.filter(
            utilisateur=request.user,
            est_epingle=True,
            message__conversation=conv,
            message__est_supprime=False,
        ).values_list("message_id", flat=True)
    )
    message_ids_masques = set(
        PreferenceMessage.objects.filter(
            utilisateur=request.user,
            est_supprime_personnel=True,
            message__conversation=conv,
        ).values_list("message_id", flat=True)
    )
    contexte = {
        "conversation": conv,
        "page": page,
        "autre": autre,
        "conversations_transfert": conversations_transfert,
        "archivees": participation.est_archivee,
        "message_ids_epingles": message_ids_epingles,
        "message_ids_masques": message_ids_masques,
        "poll_cursor": timezone.now().isoformat(),
        "preference_fond": preference_fond,
        "background_options": PreferenceConversation.FOND_CHOICES,
        "fond_image_url": (
            reverse("conversation_fond_image", args=[conv.pk])
            + f"?v={int(preference_fond.modifie_le.timestamp())}"
            if preference_fond.image_chemin else ""
        ),
    }
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return render(request, "messagerie/_conversation_panel.html", contexte)
    return render(request, "messagerie/liste.html", {
        "conversations": user_conversations,
        **contexte,
    })


@client_required
@require_http_methods(["POST"])
def conversation_fond_modifier(request, conv_id):
    conversation = _conversation_ou_404(request.user, conv_id)
    _exiger_participant(request.user, conversation)
    image = request.FILES.get("image")
    image_format = None

    if image:
        erreur = valider_image(image)
        if erreur:
            return JsonResponse({"error": erreur}, status=400)
        from PIL import Image as PILImage
        image.seek(0)
        with PILImage.open(image) as decoded_image:
            image_format = decoded_image.format
        image.seek(0)
        formats = {
            "JPEG": (".jpg", "image/jpeg"),
            "PNG": (".png", "image/png"),
        }
        if image_format not in formats:
            return JsonResponse({"error": "Utilisez une image JPG ou PNG."}, status=400)
    else:
        fond = request.POST.get("fond", "")
        if fond not in dict(PreferenceConversation.FOND_CHOICES):
            return JsonResponse({"error": "Choisissez l’un des fonds proposés."}, status=400)

    preference, _ = PreferenceConversation.objects.get_or_create(
        conversation=conversation,
        utilisateur=request.user,
    )
    ancien_chemin = preference.image_chemin
    if image:
        extension, mime = formats[image_format]
        nouveau_chemin = default_storage.save(
            f"conversation_fonds/{request.user.pk}/{uuid.uuid4().hex}{extension}",
            image,
        )
        preference.fond = PreferenceConversation.FOND_CLASSIQUE
        preference.image_chemin = nouveau_chemin
        preference.image_mime = mime
    else:
        preference.fond = fond
        preference.image_chemin = ""
        preference.image_mime = ""
    preference.save()

    if ancien_chemin and ancien_chemin != preference.image_chemin:
        default_storage.delete(ancien_chemin)

    image_url = ""
    if preference.image_chemin:
        image_url = (
            reverse("conversation_fond_image", args=[conversation.pk])
            + f"?v={int(preference.modifie_le.timestamp())}"
        )
    return JsonResponse({
        "ok": True,
        "fond": preference.fond,
        "image_url": image_url,
    })


@client_required
@require_http_methods(["GET", "HEAD"])
def conversation_fond_image(request, conv_id):
    conversation = _conversation_ou_404(request.user, conv_id)
    _exiger_participant(request.user, conversation)
    preference = get_object_or_404(
        PreferenceConversation,
        conversation=conversation,
        utilisateur=request.user,
    )
    if not preference.image_chemin or not default_storage.exists(preference.image_chemin):
        raise Http404

    if request.method == "HEAD":
        response = HttpResponse(content_type=preference.image_mime)
        response["Content-Length"] = str(default_storage.size(preference.image_chemin))
    else:
        response = FileResponse(
            default_storage.open(preference.image_chemin, "rb"),
            content_type=preference.image_mime,
        )
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@client_required
@require_http_methods(["POST"])
def conversation_creer_privee(request):
    username = request.POST.get("username", "").strip()
    autre = Utilisateur.objects.filter(username=username, is_active=True, is_blocked=False).first()
    if not autre or autre.id == request.user.id:
        return JsonResponse({"error": "Utilisateur introuvable."}, status=404)

    # Conversation privée existante ?
    qs = Conversation.objects.filter(type=Conversation.TYPE_PRIVE)
    qs = qs.filter(participants_lies__utilisateur=request.user, participants_lies__a_quitte=False)
    qs = qs.filter(participants_lies__utilisateur=autre, participants_lies__a_quitte=False)
    existante = qs.distinct().first()
    if existante:
        if request.headers.get("x-requested-with") != "XMLHttpRequest":
            return redirect("conversation_detail", conv_id=existante.id)
        return JsonResponse({"ok": True, "conversation_id": existante.id})

    conv = Conversation.objects.create(type=Conversation.TYPE_PRIVE, createur=request.user)
    ParticipantConversation.objects.create(conversation=conv, utilisateur=request.user)
    ParticipantConversation.objects.create(conversation=conv, utilisateur=autre)
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("conversation_detail", conv_id=conv.id)
    return JsonResponse({"ok": True, "conversation_id": conv.id})


@client_required
@rate_limit(par_ip, max_appels=30, fenetre_sec=60)
@require_http_methods(["POST"])
def message_envoyer(request, conv_id):
    conv = _conversation_ou_404(request.user, conv_id)
    _exiger_participant(request.user, conv)
    reponse_a, erreur_reference = _reference_message(request, conv)
    if erreur_reference:
        return JsonResponse({"error": erreur_reference}, status=400)
    texte = request.POST.get("texte", "").strip()
    fichiers = request.FILES.getlist("attachments")

    if texte:
        err = valider_message_texte(texte)
        if err:
            return JsonResponse({"error": err}, status=400)
    elif not fichiers:
        return JsonResponse({"error": "Écrivez un message ou ajoutez une pièce jointe."}, status=400)
    if len(fichiers) > 5:
        return JsonResponse({"error": "Vous pouvez joindre au maximum 5 fichiers."}, status=400)

    pieces_validees = []
    for fichier in fichiers:
        erreur, piece = _valider_piece_jointe_message(fichier)
        if erreur:
            return JsonResponse({"error": erreur}, status=400)
        pieces_validees.append((fichier, piece))
    if sum(fichier.size for fichier, _ in pieces_validees) > 100 * 1024 * 1024:
        return JsonResponse({"error": "La taille totale des pièces jointes ne doit pas dépasser 100 Mo."}, status=400)

    msg = Message.objects.create(
        conversation=conv, expediteur=request.user,
        reponse_a=reponse_a,
        type=(
            Message.TYPE_IMAGE
            if pieces_validees and all(piece["type"] == "image" for _, piece in pieces_validees)
            else Message.TYPE_FICHIER if pieces_validees else Message.TYPE_TEXTE
        ),
        contenu=texte,
    )
    for fichier, piece in pieces_validees:
        chemin = default_storage.save(
            f"messages/{uuid.uuid4().hex}.{piece['extension']}",
            fichier,
        )
        PieceJointe.objects.create(
            message=msg,
            chemin=chemin,
            nom_original=os.path.basename(fichier.name)[:255],
            mime=piece["mime"],
            taille_octets=fichier.size,
        )
    conv.marquer_activite()

    # Notifier les autres participants
    for p in conv.participants_lies.exclude(utilisateur=request.user).select_related("utilisateur"):
        _creer_notif(p.utilisateur, request.user, Notification.TYPE_MESSAGE,
                     f"{request.user.username} : {texte[:60]}" if texte else
                     f"{request.user.username} vous a envoyé des pièces jointes.",
                     lien=f"/messages/{conv.id}/")

    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("conversation_detail", conv_id=conv.id)
    return JsonResponse(_serialiser_message(msg, request.user))


def _valider_piece_jointe_message(fichier):
    extension = fichier.name.rsplit(".", 1)[-1].lower() if "." in fichier.name else ""
    mime = (fichier.content_type or "").split(";", 1)[0].strip().lower()
    if fichier.size <= 0:
        return "Le fichier est vide.", None

    image_mimes = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png"}
    if extension in image_mimes and mime == image_mimes[extension]:
        erreur = valider_image(fichier)
        return (erreur, None) if erreur else (None, {"type": "image", "mime": mime, "extension": extension})

    video_extensions = {"mp4", "m4v", "webm", "mov"}
    if extension in video_extensions:
        erreur = valider_video_publication(fichier, max_octets=100 * 1024 * 1024)
        if erreur:
            return erreur, None
        return None, {"type": "video", "mime": mime, "extension": extension}

    documents = {
        "pdf": ("application/pdf", b"%PDF-"),
        "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", b"PK\x03\x04"),
        "txt": ("text/plain", None),
    }
    if extension not in documents or mime != documents[extension][0]:
        return "Type de pièce jointe non accepté. Utilisez JPG, PNG, MP4, WebM, MOV, PDF, DOCX ou TXT.", None
    if fichier.size > 20 * 1024 * 1024:
        return "Les documents ne doivent pas dépasser 20 Mo.", None

    position = fichier.tell()
    signature = fichier.read(8)
    fichier.seek(position)
    expected_signature = documents[extension][1]
    if expected_signature and not signature.startswith(expected_signature):
        return "Le fichier ne correspond pas au format annoncé.", None
    if extension == "txt":
        position = fichier.tell()
        contenu_initial = fichier.read(1024)
        fichier.seek(position)
        if b"\x00" in contenu_initial:
            return "Le fichier texte n'est pas valide.", None
    return None, {"type": "document", "mime": mime, "extension": extension}


def _serialiser_message(message, utilisateur):
    vocal_id = message.vocal.pk if message.type == Message.TYPE_VOCAL and hasattr(message, "vocal") else None
    duree = message.vocal.duree_secondes if vocal_id else None
    reponse = message.reponse_a
    if reponse and (reponse.est_supprime or _message_masque_pour(reponse, utilisateur)):
        reponse = None
    transfere = message.transfere_de
    preferences = getattr(message, "preferences_utilisateur", None)
    if preferences is None:
        preference = PreferenceMessage.objects.filter(
            message=message, utilisateur=utilisateur
        ).first()
    else:
        preference = preferences[0] if preferences else None
    return {
        "ok": True,
        "id": message.id,
        "texte": message.contenu,
        "auteur": message.expediteur.username if message.expediteur else "Brigi+ Chat",
        "date": message.date_envoi.isoformat(),
        "date_modification": message.date_modification.isoformat() if message.date_modification else None,
        "type": message.type,
        "own": message.expediteur_id == utilisateur.id,
        "est_epingle": preference.est_epingle if preference else False,
        "est_modifie": message.est_modifie,
        "reponse_a": {
            "id": reponse.pk,
            "auteur": reponse.expediteur.username if reponse.expediteur else "Brigi+ Chat",
            "texte": _resume_message(reponse),
        } if reponse else None,
        "transfere_de": {
            "auteur": transfere.expediteur.username if transfere.expediteur else "Brigi+ Chat",
        } if transfere else None,
        "vocal_id": vocal_id,
        "duree": duree,
        "pieces_jointes": [{
            "id": piece.id,
            "nom": piece.nom_original,
            "mime": piece.mime,
            "taille": piece.taille_octets,
            "url": reverse("message_piece_jointe", args=[piece.id]),
        } for piece in message.pieces_jointes.all()],
    }


@client_required
@rate_limit(par_ip, max_appels=30, fenetre_sec=60)
@require_http_methods(["POST"])
def message_modifier(request, conv_id, message_id):
    conv = _conversation_ou_404(request.user, conv_id)
    _exiger_participant(request.user, conv)
    message = get_object_or_404(
        Message.objects.filter(conversation=conv, est_supprime=False).exclude(
            preferences__utilisateur=request.user,
            preferences__est_supprime_personnel=True,
        ),
        pk=message_id,
    )
    if message.type not in TYPES_MESSAGE_MODIFIABLES:
        return JsonResponse({"error": "Ce type de message ne peut pas être modifié."}, status=400)

    texte = request.POST.get("texte", "").strip()
    if texte:
        erreur = valider_message_texte(texte)
        if erreur:
            return JsonResponse({"error": erreur}, status=400)
    elif not message.pieces_jointes.exists():
        return JsonResponse({"error": "Un message texte ne peut pas être vide."}, status=400)

    message.contenu = texte
    message.est_modifie = True
    message.date_modification = timezone.now()
    message.save(update_fields=["contenu", "est_modifie", "date_modification"])
    return JsonResponse(_serialiser_message(message, request.user))


@client_required
@rate_limit(par_ip, max_appels=20, fenetre_sec=60)
@require_http_methods(["POST"])
def message_transfere(request, conv_id, message_id):
    conversation_source = _conversation_ou_404(request.user, conv_id)
    _exiger_participant(request.user, conversation_source)
    message_source = get_object_or_404(
        Message.objects.filter(conversation=conversation_source, est_supprime=False).exclude(
            preferences__utilisateur=request.user,
            preferences__est_supprime_personnel=True,
        ),
        pk=message_id,
    )
    if message_source.type in (Message.TYPE_APPEL, Message.TYPE_SYSTEME):
        return JsonResponse({"error": "Ce message système ne peut pas être transféré."}, status=400)

    try:
        destination_id = int(request.POST.get("conversation_id", ""))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Choisissez une conversation de destination."}, status=400)
    conversation_destination = _conversation_ou_404(request.user, destination_id)
    if conversation_destination.pk == conversation_source.pk:
        return JsonResponse({"error": "Choisissez une autre conversation."}, status=400)

    with transaction.atomic():
        transfert = Message.objects.create(
            conversation=conversation_destination,
            expediteur=request.user,
            type=message_source.type,
            contenu=message_source.contenu,
            transfere_de=message_source,
        )
        PieceJointe.objects.bulk_create([
            PieceJointe(
                message=transfert,
                chemin=piece.chemin,
                nom_original=piece.nom_original,
                mime=piece.mime,
                taille_octets=piece.taille_octets,
            )
            for piece in message_source.pieces_jointes.all()
        ])
        if message_source.type == Message.TYPE_VOCAL:
            vocal = get_object_or_404(MessageVocal, message=message_source)
            MessageVocal.objects.create(
                message=transfert,
                chemin_audio=vocal.chemin_audio,
                duree_secondes=vocal.duree_secondes,
                mime=vocal.mime,
                taille_octets=vocal.taille_octets,
                waveform=vocal.waveform,
                transcription=vocal.transcription,
            )
        conversation_destination.marquer_activite()
        for participant in conversation_destination.participants_lies.exclude(
            utilisateur=request.user
        ).select_related("utilisateur"):
            _creer_notif(
                participant.utilisateur,
                request.user,
                Notification.TYPE_MESSAGE,
                f"{request.user.username} vous a transféré un message.",
                lien=f"/messages/{conversation_destination.pk}/",
            )

    return JsonResponse({
        **_serialiser_message(transfert, request.user),
        "conversation_id": conversation_destination.pk,
    })


@client_required
@require_http_methods(["GET", "HEAD"])
def message_piece_jointe(request, piece_id):
    piece = get_object_or_404(
        PieceJointe.objects.select_related("message__conversation"),
        pk=piece_id,
    )
    _exiger_participant(request.user, piece.message.conversation)
    if piece.message.est_supprime or _message_masque_pour(piece.message, request.user):
        raise Http404
    if not default_storage.exists(piece.chemin):
        raise Http404

    taille = default_storage.size(piece.chemin)
    mime = piece.mime or "application/octet-stream"
    inline = mime.startswith(("image/", "video/"))
    disposition = content_disposition_header(
        as_attachment=not inline,
        filename=piece.nom_original or "piece-jointe",
    )
    if request.method == "HEAD":
        response = HttpResponse(content_type=mime)
        response["Content-Length"] = str(taille)
        response["Accept-Ranges"] = "bytes"
        response["Content-Disposition"] = disposition
        response["X-Content-Type-Options"] = "nosniff"
        return response

    range_header = request.headers.get("Range")
    if not range_header:
        response = FileResponse(default_storage.open(piece.chemin, "rb"), content_type=mime)
        response["Accept-Ranges"] = "bytes"
        response["Content-Disposition"] = disposition
        response["X-Content-Type-Options"] = "nosniff"
        return response

    match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
    if not match or taille == 0:
        response = HttpResponse(status=416)
        response["Content-Range"] = f"bytes */{taille}"
        return response
    debut_texte, fin_texte = match.groups()
    try:
        if not debut_texte:
            suffixe = int(fin_texte or "0")
            if suffixe <= 0:
                response = HttpResponse(status=416)
                response["Content-Range"] = f"bytes */{taille}"
                return response
            debut = max(0, taille - suffixe)
            fin = taille - 1
        else:
            debut = int(debut_texte)
            fin = int(fin_texte) if fin_texte else taille - 1
    except ValueError:
        response = HttpResponse(status=416)
        response["Content-Range"] = f"bytes */{taille}"
        return response
    if debut >= taille or fin < debut:
        response = HttpResponse(status=416)
        response["Content-Range"] = f"bytes */{taille}"
        return response
    fin = min(fin, taille - 1)
    longueur = fin - debut + 1
    fichier = default_storage.open(piece.chemin, "rb")
    fichier.seek(debut)

    def lire_range():
        restant = longueur
        try:
            while restant:
                bloc = fichier.read(min(64 * 1024, restant))
                if not bloc:
                    break
                restant -= len(bloc)
                yield bloc
        finally:
            fichier.close()

    response = StreamingHttpResponse(lire_range(), status=206, content_type=mime)
    response["Content-Length"] = str(longueur)
    response["Content-Range"] = f"bytes {debut}-{fin}/{taille}"
    response["Accept-Ranges"] = "bytes"
    response["Content-Disposition"] = disposition
    response["X-Content-Type-Options"] = "nosniff"
    return response


@client_required
@require_http_methods(["GET"])
def conversation_messages_recents(request, conv_id):
    conv = _conversation_ou_404(request.user, conv_id)
    _exiger_participant(request.user, conv)
    try:
        after_id = max(0, int(request.GET.get("after", "0")))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Curseur invalide."}, status=400)
    modified_after = request.GET.get("modified_after")
    if modified_after:
        modified_after = parse_datetime(modified_after)
        if not modified_after:
            return JsonResponse({"error": "Curseur de modification invalide."}, status=400)
        if timezone.is_naive(modified_after):
            modified_after = timezone.make_aware(modified_after, timezone.get_current_timezone())
    cursor = timezone.now()
    messages = conv.messages.filter(pk__gt=after_id, est_supprime=False).exclude(
        preferences__utilisateur=request.user,
        preferences__est_supprime_personnel=True,
    ).select_related(
        "expediteur", "vocal", "reponse_a__expediteur", "transfere_de__expediteur"
    ).prefetch_related(
        "pieces_jointes", "reponse_a__pieces_jointes",
        Prefetch(
            "preferences",
            queryset=PreferenceMessage.objects.filter(utilisateur=request.user),
            to_attr="preferences_utilisateur",
        ),
    ).order_by("date_envoi")[:50]
    items = [_serialiser_message(item, request.user) for item in messages]
    modified_items = []
    deleted_ids = []
    if modified_after:
        modified_messages = conv.messages.filter(
            est_supprime=False,
            date_modification__gt=modified_after
        ).exclude(
            preferences__utilisateur=request.user,
            preferences__est_supprime_personnel=True,
        ).select_related(
            "expediteur", "vocal", "reponse_a__expediteur", "transfere_de__expediteur"
        ).prefetch_related(
            "pieces_jointes", "reponse_a__pieces_jointes",
            Prefetch(
                "preferences",
                queryset=PreferenceMessage.objects.filter(utilisateur=request.user),
                to_attr="preferences_utilisateur",
            ),
        ).order_by("date_modification")[:50]
        modified_items = [_serialiser_message(item, request.user) for item in modified_messages]
        deleted_ids = list(
            conv.messages.filter(
                est_supprime=True,
                date_modification__gt=modified_after,
            ).values_list("pk", flat=True)
        )
    return JsonResponse({
        "items": items,
        "modified": modified_items,
        "deleted": deleted_ids,
        "cursor": cursor.isoformat(),
    })


@client_required
def messages_non_lus_count(request):
    total = 0
    participations = ParticipantConversation.objects.filter(utilisateur=request.user, a_quitte=False).select_related("conversation")
    for participation in participations:
        qs = participation.conversation.messages.exclude(expediteur=request.user)
        if participation.dernier_message_lu_id:
            qs = qs.filter(pk__gt=participation.dernier_message_lu_id)
        total += qs.count()
    return JsonResponse({"count": total})


@client_required
@require_http_methods(["POST"])
def conversation_marquer_lu(request, conv_id):
    conv = _conversation_ou_404(request.user, conv_id)
    p = _exiger_participant(request.user, conv)
    dernier = conv.messages.aggregate(Max("id"))["id__max"]
    if dernier:
        p.dernier_message_lu_id = dernier
        p.save(update_fields=["dernier_message_lu_id"])
    return JsonResponse({"ok": True})


@client_required
@require_http_methods(["POST"])
def vocal_envoyer(request, conv_id):
    conv = _conversation_ou_404(request.user, conv_id)
    _exiger_participant(request.user, conv)
    reponse_a, erreur_reference = _reference_message(request, conv)
    if erreur_reference:
        return JsonResponse({"error": erreur_reference}, status=400)

    fichier = request.FILES.get("audio")
    if not fichier:
        return JsonResponse({"error": "Fichier audio requis."}, status=400)

    err = valider_fichier_vocal(fichier, max_octets=VOCAL_MAX_OCTETS, mimes=MIME_VOCAL_AUTORISES)
    if err:
        return JsonResponse({"error": err}, status=400)

    duree = int(float(request.POST.get("duree", "0") or 0))
    if duree <= 0 or duree > 300:
        return JsonResponse({"error": "Durée invalide (1–300 s)."}, status=400)

    chemin, taille = _sauver_audio(fichier, request.user.id)

    msg = Message.objects.create(
        conversation=conv, expediteur=request.user, type=Message.TYPE_VOCAL,
        contenu="Message vocal", reponse_a=reponse_a,
    )
    MessageVocal.objects.create(
        message=msg, chemin_audio=chemin, duree_secondes=duree,
        mime=(fichier.content_type or "").split(";", 1)[0].strip().lower(),
        taille_octets=taille,
    )
    conv.marquer_activite()

    for p in conv.participants_lies.exclude(utilisateur=request.user):
        _creer_notif(p.utilisateur, request.user, Notification.TYPE_MESSAGE,
                     f"{request.user.username} vous a envoyé un message vocal.",
                     lien=f"/messages/{conv.id}/")

    return JsonResponse(_serialiser_message(msg, request.user))


@client_required
def vocal_stream(request, vocal_id):
    """Sert le fichier audio après contrôle d'accès (SEC-12)."""
    vocal = get_object_or_404(MessageVocal.objects.select_related("message"), pk=vocal_id)
    conv = vocal.message.conversation
    _exiger_participant(request.user, conv)  # 404 si pas participant
    if _message_masque_pour(vocal.message, request.user):
        raise Http404

    absolu = os.path.join(settings.MEDIA_ROOT, vocal.chemin_audio)
    if not os.path.exists(absolu):
        raise Http404
    return FileResponse(open(absolu, "rb"), content_type=vocal.mime)


@client_required
@require_http_methods(["POST"])
def vocal_marquer_ecoute(request, vocal_id):
    vocal = get_object_or_404(MessageVocal.objects.select_related("message"), pk=vocal_id)
    _exiger_participant(request.user, vocal.message.conversation)
    if _message_masque_pour(vocal.message, request.user):
        raise Http404
    position = float(request.POST.get("position", "0") or 0)
    EcouteVocal.objects.update_or_create(
        vocal=vocal, utilisateur=request.user,
        defaults={"position_arret": position},
    )
    return JsonResponse({"ok": True})


def _participant_appel_ou_404(user, appel_id):
    return get_object_or_404(
        ParticipantAppel.objects.select_related("appel", "appel__conversation"),
        appel_id=appel_id, utilisateur=user,
    )


@client_required
@require_http_methods(["POST"])
def appel_initier(request, conv_id):
    conv = _conversation_ou_404(request.user, conv_id)
    _exiger_participant(request.user, conv)

    type_appel = request.POST.get("type", "audio")
    if type_appel not in (Appel.TYPE_AUDIO, Appel.TYPE_VIDEO):
        return JsonResponse({"error": "Type d'appel invalide."}, status=400)

    # Refuser si un appel est déjà actif dans cette conversation
    if conv.appels.filter(statut__in=[Appel.STATUT_SONNE, Appel.STATUT_EN_COURS]).exists():
        return JsonResponse({"error": "Un appel est déjà en cours."}, status=409)

    room = f"room_{conv.id}_{uuid.uuid4().hex[:8]}"
    appel = Appel.objects.create(
        conversation=conv, initiateur=request.user, type=type_appel,
        statut=Appel.STATUT_SONNE, room_id=room,
    )

    # Bulle système dans la conversation
    libelle = "Appel audio" if type_appel == Appel.TYPE_AUDIO else "Appel vidéo"
    msg = Message.objects.create(
        conversation=conv, expediteur=request.user, type=Message.TYPE_APPEL,
        contenu=libelle,
    )
    appel.message_systeme = msg
    appel.save(update_fields=["message_systeme"])

    # Participants
    ParticipantAppel.objects.create(
        appel=appel, utilisateur=request.user, statut=ParticipantAppel.STATUT_CONNECTE,
        est_initiateur=True, date_connexion=timezone.now(),
    )
    autres = conv.participants_lies.exclude(utilisateur=request.user).select_related("utilisateur")
    for p in autres:
        ParticipantAppel.objects.create(
            appel=appel, utilisateur=p.utilisateur, statut=ParticipantAppel.STATUT_SONNE,
        )
        _creer_notif(p.utilisateur, request.user, Notification.TYPE_APPEL,
                     f"Appel {type_appel} entrant de {request.user.username}.",
                     lien=f"/messages/{conv.id}/appel/{appel.id}/")

    conv.marquer_activite()
    return JsonResponse({
        "ok": True, "appel_id": appel.id, "room_id": appel.room_id,
        "type": appel.type, "statut": appel.statut,
    })


@client_required
@require_http_methods(["GET", "POST"])
def appel_etat(request, appel_id):
    """Polling d'état — utilisé par le client pour suivre l'évolution."""
    pa = _participant_appel_ou_404(request.user, appel_id)
    appel = pa.appel
    # Si la sonnerie a expiré sans réponse
    if appel.statut == Appel.STATUT_SONNE:
        ecoule = (timezone.now() - appel.date_debut).total_seconds()
        if ecoule > APPEL_SONNERIE_SECONDES:
            appel.statut = Appel.STATUT_MANQUE
            appel.date_sonnerie_fin = timezone.now()
            appel.save(update_fields=["statut", "date_sonnerie_fin"])
            ParticipantAppel.objects.filter(
                appel=appel, statut=ParticipantAppel.STATUT_SONNE
            ).update(statut=ParticipantAppel.STATUT_MANQUE)

    return JsonResponse({
        "appel_id": appel.id,
        "statut": appel.statut,
        "type": appel.type,
        "room_id": appel.room_id,
        "initiateur": appel.initiateur.username,
        "mon_statut": pa.statut,
        "participants": [{
            "username": p.utilisateur.username,
            "statut": p.statut,
            "peer_id": p.peer_id,
            "micro_coupe": p.micro_coupe,
            "camera_coupee": p.camera_coupee,
        } for p in appel.participants_appel.select_related("utilisateur")],
        "duree": appel.duree_secondes,
    })


@client_required
def appel_en_attente(request):
    pa = ParticipantAppel.objects.filter(
        utilisateur=request.user,
        statut=ParticipantAppel.STATUT_SONNE,
        appel__statut=Appel.STATUT_SONNE,
    ).select_related("appel", "appel__conversation", "appel__initiateur").first()
    if not pa:
        return JsonResponse({"appel": None})
    return JsonResponse({
        "appel": {
            "id": pa.appel.id,
            "conv_id": pa.appel.conversation.id,
            "type": pa.appel.type,
            "initiateur": pa.appel.initiateur.username,
        }
    })


@client_required
@require_http_methods(["POST"])
def bloquer_utilisateur(request, username):
    cible = get_object_or_404(Utilisateur, username=username, is_active=True)
    if cible.id == request.user.id:
        return JsonResponse({"error": "Auto-blocage interdit."}, status=400)
    Blocage.objects.get_or_create(bloqueur=request.user, bloque=cible)
    Abonnement.objects.filter(
        Q(abonne=request.user, suivi=cible) | Q(abonne=cible, suivi=request.user)
    ).delete()
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("profil", username=cible.username)
    return JsonResponse({"ok": True})


@client_required
@require_http_methods(["POST"])
def debloquer_utilisateur(request, username):
    cible = get_object_or_404(Utilisateur, username=username)
    Blocage.objects.filter(bloqueur=request.user, bloque=cible).delete()
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("profil", username=cible.username)
    return JsonResponse({"ok": True})


@client_required
def blocages_liste(request):
    blocages = (
        Blocage.objects.filter(bloqueur=request.user)
        .select_related("bloque").order_by("-date")
    )
    return render(request, "comptes/blocages.html", {"blocages": blocages})

@client_required
@require_http_methods(["POST"])
def appel_accepter(request, appel_id):
    pa = _participant_appel_ou_404(request.user, appel_id)
    appel = pa.appel
    if appel.statut not in (Appel.STATUT_SONNE,):
        return JsonResponse({"error": "Appel non disponible."}, status=409)

    pa.statut = ParticipantAppel.STATUT_CONNECTE
    pa.date_connexion = timezone.now()
    pa.save(update_fields=["statut", "date_connexion"])
    appel.marquer_en_cours()
    return JsonResponse({"ok": True, "room_id": appel.room_id})


@client_required
@require_http_methods(["POST"])
def appel_refuser(request, appel_id):
    pa = _participant_appel_ou_404(request.user, appel_id)
    if pa.statut != ParticipantAppel.STATUT_SONNE:
        return JsonResponse({"error": "Pas en sonnerie."}, status=409)
    pa.statut = ParticipantAppel.STATUT_REFUSE
    pa.save(update_fields=["statut"])
    # Si c'était un appel 1-à-1, marquer l'appel comme refusé
    if pa.appel.participants_appel.count() == 2:
        pa.appel.terminer(statut=Appel.STATUT_REFUSE)
    return JsonResponse({"ok": True})


@client_required
@require_http_methods(["POST"])
def appel_raccrocher(request, appel_id):
    pa = _participant_appel_ou_404(request.user, appel_id)
    pa.statut = ParticipantAppel.STATUT_QUITTE
    pa.date_deconnexion = timezone.now()
    if pa.date_connexion:
        pa.duree_secondes = int((pa.date_deconnexion - pa.date_connexion).total_seconds())
    pa.save(update_fields=["statut", "date_deconnexion", "duree_secondes"])

    # Reste-t-il des connectés ?
    restants = pa.appel.participants_appel.filter(
        statut=ParticipantAppel.STATUT_CONNECTE
    ).exclude(pk=pa.pk).count()
    if restants == 0:
        pa.appel.terminer(statut=Appel.STATUT_TERMINE)
        # Message système mis à jour dans le fil
        if pa.appel.message_systeme:
            msg = pa.appel.message_systeme
            msg.contenu = f"{msg.contenu} — terminé ({pa.appel.duree_secondes}s)"
            msg.save(update_fields=["contenu"])
    return JsonResponse({"ok": True})


@client_required
@require_http_methods(["POST"])
def appel_toggle_media(request, appel_id):
    """Couper/réactiver micro ou caméra."""
    pa = _participant_appel_ou_404(request.user, appel_id)
    champ = request.POST.get("champ")
    if champ not in ("micro_coupe", "camera_coupee"):
        return JsonResponse({"error": "Champ invalide."}, status=400)
    setattr(pa, champ, not getattr(pa, champ))
    pa.save(update_fields=[champ])
    return JsonResponse({"ok": True, champ: getattr(pa, champ)})


# ---------- Signalisation WebRTC (offer / answer / ICE) ----------

@client_required
@require_http_methods(["POST"])
def appel_signal_send(request, appel_id):
    pa = _participant_appel_ou_404(request.user, appel_id)
    dest_username = request.POST.get("destinataire")
    type_sig = request.POST.get("type")
    payload = request.POST.get("payload")

    if type_sig not in dict(SignalisationAppel.TYPE_CHOICES):
        return JsonResponse({"error": "Type de signalisation invalide."}, status=400)
    if not payload:
        return JsonResponse({"error": "Payload requis."}, status=400)

    dest = ParticipantAppel.objects.filter(
        appel=pa.appel, utilisateur__username=dest_username
    ).select_related("utilisateur").first()
    if not dest:
        return JsonResponse({"error": "Destinataire absent de l'appel."}, status=404)

    import json
    try:
        data = json.loads(payload) if isinstance(payload, str) else payload
    except json.JSONDecodeError:
        return JsonResponse({"error": "Payload JSON invalide."}, status=400)

    SignalisationAppel.objects.create(
        appel=pa.appel, expediteur=request.user,
        destinataire=dest.utilisateur, type=type_sig, payload=data,
    )
    return JsonResponse({"ok": True})


@client_required
@require_http_methods(["POST"])
def appel_signal_poll(request, appel_id):
    """Le client récupère les messages de signalisation en attente."""
    pa = _participant_appel_ou_404(request.user, appel_id)
    sigs = SignalisationAppel.objects.filter(
        appel=pa.appel, destinataire=request.user, consomme=False
    ).order_by("date_creation")[:50]

    data = [{"id": s.id, "expediteur": s.expediteur.username,
             "type": s.type, "payload": s.payload} for s in sigs]
    SignalisationAppel.objects.filter(id__in=[s["id"] for s in data]).update(consomme=True)
    return JsonResponse({"signaux": data})


@client_required
@require_http_methods(["POST"])
def appel_set_peer(request, appel_id):
    """Le client annonce son peer_id WebRTC (créé côté navigateur)."""
    pa = _participant_appel_ou_404(request.user, appel_id)
    peer_id = request.POST.get("peer_id", "").strip()
    if not peer_id:
        return JsonResponse({"error": "peer_id requis."}, status=400)
    pa.peer_id = peer_id
    pa.save(update_fields=["peer_id"])
    return JsonResponse({"ok": True})


# Toutes les vues suivantes exigent la session admin distincte.
@admin_required
def tableau_de_bord(request):
    stats = {
        "utilisateurs": Utilisateur.objects.count(),
        "publications": Publication.objects.filter(est_supprimee=False).count(),
        "commentaires": Commentaire.objects.filter(est_supprime=False).count(),
        "signalements_en_attente": Signalement.objects.filter(statut=Signalement.STATUT_EN_ATTENTE).count(),
        "likes": Like.objects.count(),
    }
    return render(request, "administration/dashboard.html", {"stats": stats})


@admin_required
def utilisateurs_liste(request):
    q = request.GET.get("q", "").strip()
    role = request.GET.get("role", "").strip()
    statut = request.GET.get("statut", "").strip()
    online = request.GET.get("online", "").strip()

    qs = Utilisateur.objects.all()
    if q:
        qs = qs.filter(Q(username__icontains=q) | Q(email__icontains=q))
    if role in {Utilisateur.ROLE_ADMIN, Utilisateur.ROLE_CLIENT, Utilisateur.ROLE_VISITEUR}:
        qs = qs.filter(role=role)
    if statut == "actif":
        qs = qs.filter(is_active=True, is_blocked=False)
    elif statut == "bloque":
        qs = qs.filter(is_blocked=True)
    elif statut == "inactif":
        qs = qs.filter(is_active=False)
    if online == "1":
        qs = qs.filter(is_online=True)

    qs = qs.order_by("-date_inscription")
    page = Paginator(qs, 25).get_page(request.GET.get("page", 1))
    return render(request, "administration/utilisateurs.html", {
        "utilisateurs": page.object_list, "page": page,
        "q": q, "role": role, "statut": statut, "online": online,
        "roles": Utilisateur.ROLE_CHOICES,
    })
    
@admin_required
def signalement_detail(request, pk):
    s = get_object_or_404(
        Signalement.objects.select_related(
            "signaleur", "publication", "commentaire", "profil", "traite_par"
        ), pk=pk
    )
    # Contenu signalé (in extenso)
    contenu = None
    if s.publication:
        contenu = {"type": "publication", "objet": s.publication,
                   "auteur": s.publication.auteur, "images": s.publication.images.all()}
    elif s.commentaire:
        contenu = {"type": "commentaire", "objet": s.commentaire,
                   "auteur": s.commentaire.auteur, "publication": s.commentaire.publication}
    elif s.profil:
        contenu = {"type": "profil", "objet": s.profil, "auteur": s.profil}

    # Autres signalements visant le même contenu
    autres = Signalement.objects.filter(
        Q(publication=s.publication, commentaire=s.commentaire, profil=s.profil)
    ).exclude(pk=s.pk).select_related("signaleur").order_by("-date")[:20]

    # Historique du signaleur (spammeur ?)
    historique = Signalement.objects.filter(signaleur=s.signaleur).exclude(pk=s.pk).count()

    return render(request, "administration/signalement_detail.html", {
        "s": s, "contenu": contenu, "autres": autres, "historique": historique,
    })    
    

@admin_required
def admin_counts(request):
    return JsonResponse({
        "signalements_en_attente": Signalement.objects.filter(
            statut=Signalement.STATUT_EN_ATTENTE
        ).count(),
        "reels_recents": Reel.objects.filter(
            date_creation__gte=timezone.now() - timedelta(hours=24)
        ).count(),
    })


@admin_required
@require_http_methods(["POST"])
def utilisateur_bloquer(request, user_id):
    cible = get_object_or_404(Utilisateur, pk=user_id)
    if cible.pk == request.user.pk:
        return JsonResponse({"error": "Vous ne pouvez pas bloquer votre propre compte admin."}, status=400)
    if cible.role == Utilisateur.ROLE_ADMIN and Utilisateur.objects.filter(role=Utilisateur.ROLE_ADMIN, is_active=True, is_blocked=False).count() <= 1:
        return JsonResponse({"error": "Impossible de bloquer le dernier administrateur actif."}, status=400)
    cible.is_blocked = True
    cible.save(update_fields=["is_blocked"])
    AuditLog.objects.create(auteur=request.user, action="bloquer",
                            cible_type="utilisateur", cible_id=str(cible.id), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_utilisateurs")
    return JsonResponse({"ok": True})


@admin_required
@require_http_methods(["POST"])
def utilisateur_debloquer(request, user_id):
    cible = get_object_or_404(Utilisateur, pk=user_id)
    cible.is_blocked = False
    cible.save(update_fields=["is_blocked"])
    AuditLog.objects.create(auteur=request.user, action="debloquer",
                            cible_type="utilisateur", cible_id=str(cible.id), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_utilisateurs")
    return JsonResponse({"ok": True})


@admin_required
@require_http_methods(["POST"])
def utilisateur_desactiver(request, user_id):
    cible = get_object_or_404(Utilisateur, pk=user_id)
    if cible.pk == request.user.pk:
        return JsonResponse({"error": "Vous ne pouvez pas désactiver votre propre compte admin."}, status=400)
    if cible.role == Utilisateur.ROLE_ADMIN and Utilisateur.objects.filter(role=Utilisateur.ROLE_ADMIN, is_active=True).count() <= 1:
        return JsonResponse({"error": "Impossible de désactiver le dernier administrateur actif."}, status=400)
    cible.is_active = False
    cible.save(update_fields=["is_active"])
    AuditLog.objects.create(auteur=request.user, action="desactiver",
                            cible_type="utilisateur", cible_id=str(cible.id), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_utilisateurs")
    return JsonResponse({"ok": True})


@admin_required
@require_http_methods(["POST"])
def publication_supprimer(request, pk):
    pub = get_object_or_404(Publication, pk=pk)
    pub.est_supprimee = True
    pub.save(update_fields=["est_supprimee"])
    AuditLog.objects.create(auteur=request.user, action="supprimer_publication",
                            cible_type="publication", cible_id=str(pk), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_signalements")
    return JsonResponse({"ok": True})


@admin_required
@require_http_methods(["POST"])
def commentaire_supprimer_admin(request, pk):
    commentaire = get_object_or_404(Commentaire, pk=pk)
    if commentaire.reponses.exists():
        commentaire.est_supprime = True
        commentaire.texte = ""
        commentaire.save(update_fields=["est_supprime", "texte"])
    else:
        commentaire.delete()
    AuditLog.objects.create(auteur=request.user, action="supprimer_commentaire",
                            cible_type="commentaire", cible_id=str(pk), ip=_ip(request))
    return redirect("admin_signalements")


@admin_required
def signalements_liste(request):
    qs = Signalement.objects.select_related("signaleur", "publication", "commentaire", "profil", "traite_par").order_by("-date")
    return render(request, "administration/signalements.html", {"signalements": qs[:500]})


@admin_required
@require_http_methods(["POST"])
def signalement_traiter(request, pk):
    s = get_object_or_404(Signalement, pk=pk)
    statut = request.POST.get("statut", Signalement.STATUT_TRAITE)
    if statut not in {Signalement.STATUT_TRAITE, Signalement.STATUT_REJETE}:
        return JsonResponse({"error": "Statut de traitement invalide."}, status=400)
    s.statut = statut
    s.traite_par = request.user
    s.note_traitement = request.POST.get("note", "").strip()[:500]
    s.date_traitement = timezone.now()
    s.save(update_fields=["statut", "traite_par", "note_traitement", "date_traitement"])
    AuditLog.objects.create(auteur=request.user, action="traiter_signalement",
                            cible_type="signalement", cible_id=str(pk), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_signalements")
    return JsonResponse({"ok": True})


@admin_required
def utilisateur_detail(request, user_id):
    cible = get_object_or_404(Utilisateur, pk=user_id)
    publications = Publication.objects.filter(auteur=cible, est_supprimee=False).order_by("-date_creation")[:20]
    signalements = Signalement.objects.filter(
        Q(signaleur=cible) | Q(profil=cible) | Q(publication__auteur=cible) | Q(commentaire__auteur=cible)
    ).order_by("-date")[:20]
    return render(request, "administration/utilisateur_detail.html", {
        "cible": cible, "publications": publications, "signalements": signalements,
    })


@admin_required
@require_http_methods(["POST"])
def utilisateur_promouvoir(request, user_id):
    cible = get_object_or_404(Utilisateur, pk=user_id)
    if cible.is_blocked or not cible.is_active:
        return JsonResponse({"error": "Un compte bloqué ou inactif ne peut pas être promu."}, status=400)
    cible.role = Utilisateur.ROLE_ADMIN
    cible.save(update_fields=["role"])
    AuditLog.objects.create(auteur=request.user, action="promouvoir_admin",
                            cible_type="utilisateur", cible_id=str(cible.pk), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_utilisateurs")
    return JsonResponse({"ok": True})


@admin_required
@require_http_methods(["POST"])
def utilisateur_supprimer(request, user_id):
    cible = get_object_or_404(Utilisateur, pk=user_id)
    if cible.pk == request.user.pk:
        return JsonResponse({"error": "Vous ne pouvez pas supprimer votre propre compte admin."}, status=400)
    if cible.role == Utilisateur.ROLE_ADMIN and Utilisateur.objects.filter(role=Utilisateur.ROLE_ADMIN, is_active=True).count() <= 1:
        return JsonResponse({"error": "Impossible de supprimer le dernier administrateur actif."}, status=400)
    cible_id = cible.pk
    AuditLog.objects.create(auteur=request.user, action="supprimer_utilisateur",
                            cible_type="utilisateur", cible_id=str(cible_id), ip=_ip(request))
    cible.delete()
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_utilisateurs")
    return JsonResponse({"ok": True})


@admin_required
def journal_audit(request):
    journaux = AuditLog.objects.select_related("auteur").order_by("-date")[:500]
    return render(request, "administration/audit.html", {"journaux": journaux})


# ---------- Modération reels / stories ----------

@admin_required
def reels_liste(request):
    q = request.GET.get("q", "").strip()[:50]
    etat = request.GET.get("etat", "actifs")  # actifs | supprimes | tous
    qs = Reel.objects.select_related("auteur").order_by("-date_creation")
    if etat == "actifs":
        qs = qs.filter(est_actif=True)
    elif etat == "supprimes":
        qs = qs.filter(est_actif=False)
    if q:
        qs = qs.filter(Q(texte__icontains=q) | Q(auteur__username__icontains=q))
    page = Paginator(qs, 20).get_page(request.GET.get("page", 1))
    return render(request, "administration/reels.html", {
        "page": page, "reels": page.object_list, "q": q, "etat": etat,
    })


@admin_required
@require_http_methods(["POST"])
def reel_supprimer_admin(request, pk):
    reel = get_object_or_404(Reel, pk=pk)
    reel.est_actif = False
    reel.save(update_fields=["est_actif"])
    AuditLog.objects.create(auteur=request.user, action="supprimer_reel",
                            cible_type="reel", cible_id=str(pk), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_reels")
    return JsonResponse({"ok": True})


@admin_required
def stories_liste(request):
    q = request.GET.get("q", "").strip()[:50]
    qs = Story.objects.select_related("auteur").order_by("-date_creation")
    if q:
        qs = qs.filter(Q(auteur__username__icontains=q) | Q(legende__icontains=q))
    page = Paginator(qs, 20).get_page(request.GET.get("page", 1))
    return render(request, "administration/stories.html", {
        "page": page, "stories": page.object_list, "q": q,
    })


@admin_required
def recherche_globale(request):
    q = request.GET.get("q", "").strip()[:80]
    resultats = {"utilisateurs": [], "publications": [], "commentaires": [],
                 "reels": [], "signalements": []}
    if q:
        resultats["utilisateurs"] = list(
            Utilisateur.objects.filter(
                Q(username__icontains=q) | Q(email__icontains=q)
            ).order_by("username")[:20]
        )
        resultats["publications"] = list(
            Publication.objects.filter(texte__icontains=q, est_supprimee=False)
            .select_related("auteur").order_by("-date_creation")[:20]
        )
        resultats["commentaires"] = list(
            Commentaire.objects.filter(texte__icontains=q, est_supprime=False)
            .select_related("auteur").order_by("-date_creation")[:20]
        )
        resultats["reels"] = list(
            Reel.objects.filter(texte__icontains=q)
            .select_related("auteur").order_by("-date_creation")[:20]
        )
        resultats["signalements"] = list(
            Signalement.objects.filter(precision__icontains=q)
            .select_related("signaleur").order_by("-date")[:20]
        )
    total = sum(len(v) for v in resultats.values())
    return render(request, "administration/recherche.html", {
        "q": q, "resultats": resultats, "total": total,
    })

@admin_required
@require_http_methods(["POST"])
def story_supprimer_admin(request, pk):
    story = get_object_or_404(Story, pk=pk)
    # Suppression physique : la story expirera de toute façon
    story.delete()
    AuditLog.objects.create(auteur=request.user, action="supprimer_story",
                            cible_type="story", cible_id=str(pk), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_stories")
    return JsonResponse({"ok": True})

# ---------- Export CSV (SEC-15) ----------

def _neutraliser_csv(valeur):
    s = str(valeur) if valeur is not None else ""
    if s and s[0] in ("=", "+", "-", "@"):
        return "'" + s
    return s


def _csv_response(nom_fichier, header, rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    for r in rows:
        w.writerow([_neutraliser_csv(v) for v in r])
    resp = HttpResponse(buf.getvalue(), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{nom_fichier}"'
    return resp


@admin_required
@require_http_methods(["POST"])
def export_utilisateurs(request):
    rows = Utilisateur.objects.values_list("id", "username", "email", "role",
                                          "date_inscription", "is_active", "is_blocked")
    resp = _csv_response(f"utilisateurs_{timezone.now():%Y%m%d}.csv",
                         ["id", "username", "email", "role", "date", "actif", "bloque"], rows)
    ExportLog.objects.create(admin=request.user, type_export="utilisateurs",
                             nb_lignes=len(rows), ip=request.META.get("REMOTE_ADDR"))
    AuditLog.objects.create(auteur=request.user, action="export",
                            cible_type="utilisateurs", cible_id="",
                            ip=request.META.get("REMOTE_ADDR"))
    return resp


@admin_required
@require_http_methods(["POST"])
def export_publications(request):
    rows = Publication.objects.values_list("id", "auteur__username", "texte",
                                           "date_creation", "est_modifiee")
    resp = _csv_response(f"publications_{timezone.now():%Y%m%d}.csv",
                         ["id", "auteur", "texte", "date", "modifiee"], rows)
    ExportLog.objects.create(admin=request.user, type_export="publications",
                             nb_lignes=len(rows), ip=request.META.get("REMOTE_ADDR"))
    AuditLog.objects.create(auteur=request.user, action="export",
                            cible_type="publications", cible_id="",
                            ip=request.META.get("REMOTE_ADDR"))
    return resp

@admin_required
def statistiques_detaillees(request):
    jours = int(request.GET.get("jours", "30") or "30")
    jours = max(7, min(jours, 90))
    depuis = timezone.now() - timedelta(days=jours)

    # Évolution quotidienne
    def serie_par_jour(qs, champ_date="date_creation"):
        return list(
            qs.filter(**{f"{champ_date}__gte": depuis})
            .annotate(jour=TruncDate(champ_date))
            .values("jour")
            .annotate(n=Count("id"))
            .order_by("jour")
        )

    inscriptions = serie_par_jour(Utilisateur.objects.all(), "date_inscription")
    publications = serie_par_jour(Publication.objects.filter(est_supprimee=False))
    signalements = serie_par_jour(Signalement.objects.all(), "date")

    # Top utilisateurs (les plus suivis)
    top_suivis = list(
        Utilisateur.objects.filter(is_active=True, is_blocked=False)
        .annotate(nb=Count("abonnes"))
        .order_by("-nb")[:10]
    )

    # Top publications (les plus likées)
    top_pubs = list(
        Publication.objects.filter(est_supprimee=False)
        .select_related("auteur")
        .annotate(nb_likes=Count("likes"))
        .order_by("-nb_likes")[:10]
    )

    # Répartition par rôle
    repartition_roles = list(
        Utilisateur.objects.values("role").annotate(n=Count("id")).order_by("role")
    )

    # Totaux sur la période
    totaux = {
        "inscriptions": sum(x["n"] for x in inscriptions),
        "publications": sum(x["n"] for x in publications),
        "signalements": sum(x["n"] for x in signalements),
    }

    return render(request, "administration/statistiques.html", {
        "jours": jours, "depuis": depuis,
        "inscriptions": inscriptions,
        "publications": publications,
        "signalements": signalements,
        "top_suivis": top_suivis,
        "top_pubs": top_pubs,
        "repartition_roles": repartition_roles,
        "totaux": totaux,
    })
    
# ---------- Corbeille ----------

@admin_required
def corbeille(request):
    publications = Publication.objects.filter(est_supprimee=True).select_related("auteur").order_by("-date_modification")[:100]
    commentaires = Commentaire.objects.filter(est_supprime=True).select_related("auteur").order_by("-date_creation")[:100]
    reels = Reel.objects.filter(est_actif=False).select_related("auteur").order_by("-date_modification")[:100]
    return render(request, "administration/corbeille.html", {
        "publications": publications, "commentaires": commentaires, "reels": reels,
    })


@admin_required
@require_http_methods(["POST"])
def publication_restaurer(request, pk):
    pub = get_object_or_404(Publication, pk=pk)
    pub.est_supprimee = False
    pub.save(update_fields=["est_supprimee"])
    AuditLog.objects.create(auteur=request.user, action="restaurer_publication",
                            cible_type="publication", cible_id=str(pk), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_corbeille")
    return JsonResponse({"ok": True})


@admin_required
@require_http_methods(["POST"])
def publication_purger(request, pk):
    pub = get_object_or_404(Publication, pk=pk)
    pub.delete()  # suppression physique
    AuditLog.objects.create(auteur=request.user, action="purger_publication",
                            cible_type="publication", cible_id=str(pk), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_corbeille")
    return JsonResponse({"ok": True})


@admin_required
@require_http_methods(["POST"])
def commentaire_restaurer(request, pk):
    c = get_object_or_404(Commentaire, pk=pk)
    c.est_supprime = False
    c.save(update_fields=["est_supprime"])
    AuditLog.objects.create(auteur=request.user, action="restaurer_commentaire",
                            cible_type="commentaire", cible_id=str(pk), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_corbeille")
    return JsonResponse({"ok": True})


@admin_required
@require_http_methods(["POST"])
def commentaire_purger(request, pk):
    c = get_object_or_404(Commentaire, pk=pk)
    c.delete()
    AuditLog.objects.create(auteur=request.user, action="purger_commentaire",
                            cible_type="commentaire", cible_id=str(pk), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_corbeille")
    return JsonResponse({"ok": True})


@admin_required
@require_http_methods(["POST"])
def reel_restaurer_admin(request, pk):
    r = get_object_or_404(Reel, pk=pk)
    r.est_actif = True
    r.save(update_fields=["est_actif"])
    AuditLog.objects.create(auteur=request.user, action="restaurer_reel",
                            cible_type="reel", cible_id=str(pk), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_corbeille")
    return JsonResponse({"ok": True})

@admin_required
def appels_liste(request):
    q = request.GET.get("q", "").strip()[:50]
    statut = request.GET.get("statut", "").strip()
    qs = Appel.objects.select_related("initiateur", "conversation").order_by("-date_debut")
    if q:
        qs = qs.filter(initiateur__username__icontains=q)
    if statut in dict(Appel.STATUT_CHOICES):
        qs = qs.filter(statut=statut)
    page = Paginator(qs, 30).get_page(request.GET.get("page", 1))
    return render(request, "administration/appels.html", {
        "page": page, "appels": page.object_list, "q": q, "statut": statut,
        "statuts": Appel.STATUT_CHOICES,
    })


@admin_required
def appel_detail(request, pk):
    appel = get_object_or_404(
        Appel.objects.select_related("initiateur", "conversation"),
        pk=pk
    )
    participants = appel.participants_appel.select_related("utilisateur").order_by("date_invitation")
    return render(request, "administration/appel_detail.html", {
        "appel": appel, "participants": participants,
    })


# ---------- Modération des messages signalés ----------

@admin_required
def messages_signales_liste(request):
    # Messages qui sont la cible d'un signalement (via publication liée ?)
    # Note : Signalement ne cible pas Message directement. On s'appuie sur
    # les conversations où un participant a été signalé, ou on ajoute un
    # nouveau motif "message". Pour rester simple, on liste les messages
    # supprimés (soft-deleted) par les admins.
    qs = Message.objects.filter(est_supprime=True).select_related("expediteur", "conversation").order_by("-date_envoi")
    page = Paginator(qs, 30).get_page(request.GET.get("page", 1))
    return render(request, "administration/messages_signales.html", {
        "page": page, "messages": page.object_list,
    })


@admin_required
@require_http_methods(["POST"])
def message_supprimer_admin(request, pk):
    msg = get_object_or_404(Message, pk=pk)
    msg.est_supprime = True
    msg.save(update_fields=["est_supprime"])
    AuditLog.objects.create(auteur=request.user, action="supprimer_message",
                            cible_type="message", cible_id=str(pk), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_messages_signales")
    return JsonResponse({"ok": True})


@admin_required
@require_http_methods(["POST"])
def message_restaurer_admin(request, pk):
    msg = get_object_or_404(Message, pk=pk)
    msg.est_supprime = False
    msg.save(update_fields=["est_supprime"])
    AuditLog.objects.create(auteur=request.user, action="restaurer_message",
                            cible_type="message", cible_id=str(pk), ip=_ip(request))
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        return redirect("admin_messages_signales")
    return JsonResponse({"ok": True})