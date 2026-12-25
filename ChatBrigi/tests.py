from datetime import timedelta
from io import BytesIO
import json
import os
import tempfile
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse
from django.core import mail
from django.test import RequestFactory, TestCase, override_settings
from django.urls import path, reverse
from django.utils import timezone
from django.db import IntegrityError, transaction
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from .models import Utilisateur, Publication, ImagePublication, VideoPublication, Like, Commentaire, Abonnement, AuditLog, Signalement, Story, VueStory, Notification, Conversation, ParticipantConversation, PreferenceConversation, PreferenceMessage, Message, MessageVocal, PieceJointe, Reel, LikeReel, CommentaireReel, Blocage, Appel, ParticipantAppel, PasswordResetToken
from .noyau.validation import (
    valider_username, valider_email, valider_mot_de_passe,
    valider_publication, valider_commentaire, valider_message_texte,
    valider_confirmation_mdp, valider_image, valider_video_publication,
)


def _erreur_interne_pour_test(request):
    raise RuntimeError("DETAIL_TECHNIQUE_CONFIDENTIEL")


urlpatterns = [path("_test-server-error/", _erreur_interne_pour_test)]
handler500 = "ChatBrigi.noyau.views.erreur_500"


class ValidationTests(TestCase):
    def test_username_valide(self):
        self.assertIsNone(valider_username("brigi_user"))

    def test_username_invalide(self):
        self.assertIsNotNone(valider_username("ab"))

    def test_email_invalide(self):
        self.assertIsNotNone(valider_email("adresse-invalide"))

    def test_mot_de_passe_client_minimum(self):
        self.assertIsNone(valider_mot_de_passe("UneCleSolide8", "client"))

    def test_mot_de_passe_admin_minimum(self):
        self.assertIsNotNone(valider_mot_de_passe("Court123", "admin"))

    def test_publication_vide_refusee(self):
        self.assertIsNotNone(valider_publication("", []))

    def test_publication_trop_longue_refusee(self):
        self.assertIsNotNone(valider_publication("x" * 2001, []))

    def test_commentaire_vide_refuse(self):
        self.assertIsNotNone(valider_commentaire("   "))

    def test_message_trop_long_refuse(self):
        self.assertIsNotNone(valider_message_texte("x" * 1001))

    def test_confirmation_mot_de_passe(self):
        self.assertIsNotNone(valider_confirmation_mdp("abc12345", "different"))

    def test_image_faussement_renommee_jpg_refusee(self):
        fichier = SimpleUploadedFile("script.jpg", b"<script>alert(1)</script>", content_type="image/jpeg")
        self.assertIsNotNone(valider_image(fichier))

    def test_video_avec_extension_mais_sans_signature_refusee(self):
        fichier = SimpleUploadedFile("clip.mp4", b"pas une video", content_type="video/mp4")
        self.assertIsNotNone(valider_video_publication(fichier))

    def test_message_blanc_refuse(self):
        self.assertIsNotNone(valider_message_texte("   "))


class SocialRulesTests(TestCase):
    def setUp(self):
        self.auteur = Utilisateur(username="auteur", email="auteur@example.com", role="client")
        self.auteur.set_password("MotDePasseSolide8")
        self.auteur.save()
        self.client_user = Utilisateur(username="lecteur", email="lecteur@example.com", role="client")
        self.client_user.set_password("MotDePasseSolide8")
        self.client_user.save()
        self.publication = Publication.objects.create(auteur=self.auteur, texte="Publication de test")

    def ouvrir_session(self, user):
        session = self.client.session
        session["user_id"] = user.pk
        session.save()

    def test_autre_membre_ne_peut_pas_supprimer_publication_ni_commentaire(self):
        commentaire = Commentaire.objects.create(
            publication=self.publication,
            auteur=self.auteur,
            texte="Commentaire privé à son auteur",
        )
        self.ouvrir_session(self.client_user)

        publication_response = self.client.post(
            reverse("publication_supprimer_auteur", args=[self.publication.pk]),
        )
        commentaire_response = self.client.post(
            reverse("commentaire_supprimer", args=[commentaire.pk]),
        )

        self.assertEqual(publication_response.status_code, 404)
        self.assertEqual(commentaire_response.status_code, 404)
        self.publication.refresh_from_db()
        commentaire.refresh_from_db()
        self.assertFalse(self.publication.est_supprimee)
        self.assertFalse(commentaire.est_supprime)

    def test_upload_script_renomme_jpg_est_refuse_sur_le_profil(self):
        self.ouvrir_session(self.client_user)
        image_fausse = SimpleUploadedFile(
            "script.jpg",
            b"<script>alert(1)</script>",
            content_type="image/jpeg",
        )

        response = self.client.post(
            reverse("profil_photo_modifier"),
            {"type": "photo_profil", "image": image_fausse},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 400)
        self.client_user.refresh_from_db()
        self.assertFalse(self.client_user.photo_profil)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_mot_de_passe_oublie_envoie_un_lien_a_usage_unique_par_mail(self):
        response = self.client.post(
            reverse("mot_de_passe_oublie"),
            {"identifiant": self.client_user.email},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        jeton = PasswordResetToken.objects.get(utilisateur=self.client_user)
        lien = reverse("reinitialiser_mdp", args=[jeton.token])
        self.assertIn(lien, mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].to, [self.client_user.email])

        reset = self.client.post(
            lien,
            {
                "password": "NouveauMotDePasseSolide2026!",
                "password2": "NouveauMotDePasseSolide2026!",
            },
        )

        self.assertEqual(reset.status_code, 302)
        self.assertEqual(reset.url, "/connexion/?reset=1")
        self.client_user.refresh_from_db()
        self.assertTrue(self.client_user.check_password("NouveauMotDePasseSolide2026!"))
        jeton.refresh_from_db()
        self.assertTrue(jeton.utilise)

    @override_settings(GOOGLE_OAUTH={
        "client_id": "test-client",
        "client_secret": "test-secret",
        "redirect_uri": "http://127.0.0.1:8000/connexion/google/callback/",
    })
    def test_connexion_google_cree_et_connecte_un_compte_a_email_verifie(self):
        login = self.client.get(reverse("google_login"))
        self.assertEqual(login.status_code, 302)
        query = parse_qs(urlparse(login.url).query)
        self.assertEqual(query["client_id"], ["test-client"])
        state = self.client.session["google_oauth_state"]
        self.assertEqual(query["state"], [state])

        def reponse_json(payload):
            response = MagicMock()
            response.__enter__.return_value = response
            response.read.return_value = json.dumps(payload).encode()
            return response

        with patch(
            "ChatBrigi.views.urllib.request.urlopen",
            side_effect=[
                reponse_json({"access_token": "access-token"}),
                reponse_json({
                    "sub": "google-user-123",
                    "email": "google@example.com",
                    "email_verified": True,
                    "name": "Google User",
                }),
            ],
        ):
            callback = self.client.get(
                reverse("google_callback"),
                {"code": "authorization-code", "state": state},
            )

        self.assertEqual(callback.status_code, 302)
        user = Utilisateur.objects.get(google_id="google-user-123")
        self.assertTrue(user.email_verifie)
        self.assertEqual(user.email, "google@example.com")
        self.assertEqual(self.client.session["user_id"], user.pk)

    @override_settings(GOOGLE_OAUTH={
        "client_id": "test-client",
        "client_secret": "test-secret",
        "redirect_uri": "http://127.0.0.1:8000/connexion/google/callback/",
    })
    def test_connexion_google_refuse_une_adresse_non_verifiee(self):
        login = self.client.get(reverse("google_login"))
        state = self.client.session["google_oauth_state"]

        def reponse_json(payload):
            response = MagicMock()
            response.__enter__.return_value = response
            response.read.return_value = json.dumps(payload).encode()
            return response

        with patch(
            "ChatBrigi.views.urllib.request.urlopen",
            side_effect=[
                reponse_json({"access_token": "access-token"}),
                reponse_json({
                    "sub": "unverified-google-user",
                    "email": "unverified@example.com",
                    "email_verified": False,
                }),
            ],
        ):
            callback = self.client.get(
                reverse("google_callback"),
                {"code": "authorization-code", "state": state},
            )

        self.assertEqual(callback.status_code, 400)
        self.assertFalse(Utilisateur.objects.filter(email="unverified@example.com").exists())

    def test_like_unique_en_base(self):
        Like.objects.create(utilisateur=self.client_user, publication=self.publication)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Like.objects.create(utilisateur=self.client_user, publication=self.publication)

    def test_like_peut_etre_ajoute_puis_retire(self):
        self.ouvrir_session(self.client_user)
        url = reverse("publication_liker", args=[self.publication.pk])
        first = self.client.post(url, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        second = self.client.post(url, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.json()["aime"])
        self.assertFalse(second.json()["aime"])
        self.assertEqual(Like.objects.filter(publication=self.publication).count(), 0)

    def test_reaction_emoji_est_persistante_et_modifiable(self):
        self.ouvrir_session(self.client_user)
        url = reverse("publication_liker", args=[self.publication.pk])
        first = self.client.post(
            url,
            {"reaction": Like.REACTION_LOVE},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["reaction"], Like.REACTION_LOVE)

        updated = self.client.post(
            url,
            {"reaction": Like.REACTION_HAHA},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["total"], 1)
        self.assertEqual(
            Like.objects.get(utilisateur=self.client_user, publication=self.publication).reaction,
            Like.REACTION_HAHA,
        )

    def test_coeur_collectif_commence_exactement_a_dix_likes(self):
        for index in range(9):
            user = Utilisateur(
                username=f"reaction{index}",
                email=f"reaction{index}@example.com",
                role="client",
            )
            user.set_password("MotDePasseSolide8")
            user.save()
            Like.objects.create(utilisateur=user, publication=self.publication)

        self.ouvrir_session(self.client_user)
        url = reverse("publication_liker", args=[self.publication.pk])
        tenth = self.client.post(url, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(tenth.json()["total"], 10)
        self.assertTrue(tenth.json()["coeur"])

        ninth = self.client.post(url, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(ninth.json()["total"], 9)
        self.assertFalse(ninth.json()["coeur"])

    def test_commentaire_reponse_rattachee_au_parent(self):
        self.ouvrir_session(self.client_user)
        parent = Commentaire.objects.create(publication=self.publication, auteur=self.auteur, texte="Parent")
        response = self.client.post(
            reverse("commentaire_creer", args=[self.publication.pk]),
            {"texte": "Réponse", "parent_id": parent.pk},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        child = Commentaire.objects.get(pk=response.json()["id"])
        self.assertEqual(child.parent_id, parent.pk)

        nested = self.client.post(
            reverse("commentaire_creer", args=[self.publication.pk]),
            {"texte": "Réponse imbriquée", "parent_id": child.pk},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(nested.status_code, 200)
        self.assertEqual(
            Commentaire.objects.get(pk=nested.json()["id"]).parent_id,
            child.pk,
        )

    def test_suppression_commentaire_met_a_jour_le_compteur_a_zero(self):
        self.ouvrir_session(self.client_user)
        commentaire = Commentaire.objects.create(
            publication=self.publication,
            auteur=self.client_user,
            texte="À supprimer",
        )

        response = self.client.post(
            reverse("commentaire_supprimer", args=[commentaire.pk]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 0)
        self.assertFalse(Commentaire.objects.filter(pk=commentaire.pk).exists())
        feed = self.client.get(reverse("fil"))
        self.assertContains(feed, "0 commentaire(s)")

    def test_suppression_parent_conserve_le_compteur_des_reponses_actives(self):
        self.ouvrir_session(self.client_user)
        parent = Commentaire.objects.create(
            publication=self.publication,
            auteur=self.client_user,
            texte="Parent à supprimer",
        )
        reponse = Commentaire.objects.create(
            publication=self.publication,
            auteur=self.auteur,
            texte="Réponse conservée",
            parent=parent,
        )

        response = self.client.post(
            reverse("commentaire_supprimer", args=[parent.pk]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 1)
        parent.refresh_from_db()
        self.assertTrue(parent.est_supprime)
        self.assertTrue(Commentaire.objects.filter(pk=reponse.pk).exists())
        feed = self.client.get(reverse("fil"))
        self.assertContains(feed, "1 commentaire(s)")

    def test_suppression_du_dernier_commentaire_efface_les_ancetres_supprimes(self):
        self.ouvrir_session(self.client_user)
        racine = Commentaire.objects.create(
            publication=self.publication,
            auteur=self.client_user,
            texte="Commentaire racine",
        )
        reponse = Commentaire.objects.create(
            publication=self.publication,
            auteur=self.client_user,
            texte="Réponse",
            parent=racine,
        )
        derniere_reponse = Commentaire.objects.create(
            publication=self.publication,
            auteur=self.client_user,
            texte="Dernière réponse",
            parent=reponse,
        )

        for commentaire in (racine, reponse):
            response = self.client.post(
                reverse("commentaire_supprimer", args=[commentaire.pk]),
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["conserve_pour_reponses"])

        response = self.client.post(
            reverse("commentaire_supprimer", args=[derniere_reponse.pk]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 0)
        self.assertCountEqual(
            response.json()["commentaires_purges"],
            [racine.pk, reponse.pk, derniere_reponse.pk],
        )
        self.assertFalse(Commentaire.objects.filter(publication=self.publication).exists())
        feed = self.client.get(reverse("fil"))
        self.assertContains(feed, "0 commentaire(s)")
        self.assertNotContains(feed, f'id="comment-item-{racine.pk}"')
        self.assertNotContains(feed, f'id="comment-item-{reponse.pk}"')
        self.assertNotContains(feed, f'id="comment-item-{derniere_reponse.pk}"')

    def test_fil_ne_montre_pas_les_fils_entierement_supprimes_existants(self):
        racine = Commentaire.objects.create(
            publication=self.publication,
            auteur=self.auteur,
            texte="",
            est_supprime=True,
        )
        Commentaire.objects.create(
            publication=self.publication,
            auteur=self.auteur,
            texte="",
            est_supprime=True,
            parent=racine,
        )
        self.ouvrir_session(self.client_user)

        response = self.client.get(reverse("fil"))

        self.assertContains(response, "0 commentaire(s)")
        self.assertNotContains(response, f'id="comment-item-{racine.pk}"')

    def test_fil_affiche_tous_les_amis_et_leur_statut_dans_la_barre_laterale(self):
        maintenant = timezone.now()
        ami_connecte = Utilisateur.objects.create(
            username="ami_connecte",
            email="ami_connecte@example.com",
            role="client",
            is_online=True,
            last_seen=maintenant,
        )
        ami_absent = Utilisateur.objects.create(
            username="ami_absent",
            email="ami_absent@example.com",
            role="client",
            is_online=True,
            last_seen=maintenant - timedelta(minutes=6),
        )
        non_ami_connecte = Utilisateur.objects.create(
            username="non_ami_connecte",
            email="non_ami_connecte@example.com",
            role="client",
            is_online=True,
            last_seen=maintenant,
        )
        for ami in (ami_connecte, ami_absent):
            Abonnement.objects.create(abonne=self.client_user, suivi=ami)
            Abonnement.objects.create(abonne=ami, suivi=self.client_user)
        Abonnement.objects.create(abonne=self.client_user, suivi=non_ami_connecte)

        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("fil"))
        contenu = response.content.decode()
        barre_laterale = contenu.split(
            '<aside class="feed-sidebar feed-sidebar-right">', 1
        )[1].split("</aside>", 1)[0]

        self.assertIn("Mes amis", barre_laterale)
        self.assertIn("ami_connecte", barre_laterale)
        self.assertIn("ami_absent", barre_laterale)
        self.assertNotIn("non_ami_connecte", barre_laterale)
        self.assertNotIn("Conseil du jour", barre_laterale)
        self.assertEqual(barre_laterale.count('class="feed-online-indicator"'), 1)

    def test_fil_reduit_le_menu_lateral_en_retirant_messages_et_notifications(self):
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("fil"))
        contenu = response.content.decode()
        menu = contenu.split('<nav class="feed-menu"', 1)[1].split("</nav>", 1)[0]

        self.assertNotIn("Messages", menu)
        self.assertNotIn("Notifications", menu)
        self.assertIn("Blocages", menu)
        self.assertIn("Paramètres", menu)

    def test_bouton_theme_est_dans_les_parametres_et_non_dans_le_fil(self):
        self.ouvrir_session(self.client_user)

        parametres = self.client.get(reverse("parametres"))
        fil = self.client.get(reverse("fil"))

        self.assertContains(parametres, 'id="themeToggle"')
        self.assertContains(parametres, 'id="themeLabel"')
        self.assertNotContains(fil, 'id="themeToggle"')

    def test_fil_affiche_les_commentaires_dans_une_fenetre_dediee(self):
        Commentaire.objects.create(
            publication=self.publication,
            auteur=self.auteur,
            texte="Commentaire dans la fenêtre",
        )
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("fil"))
        content = response.content.decode()
        dialog_start = content.index(
            f'<dialog class="feed-comments-dialog" id="comments-dialog-{self.publication.pk}"'
        )
        dialog_end = content.index("</dialog>", dialog_start) + len("</dialog>")
        dialog = content[dialog_start:dialog_end]
        self.assertIn("Commentaire dans la fenêtre", dialog)
        self.assertNotIn("Commentaire dans la fenêtre", content[:dialog_start] + content[dialog_end:])
        self.assertIn(f'id="comment-form-{self.publication.pk}"', dialog)
        self.assertIn(f'id="comment-count-{self.publication.pk}"', content)
        self.assertContains(response, 'data-reaction-choice="love"')
        self.assertContains(response, 'aria-label="Envoyer le commentaire"')

    def test_auto_abonnement_interdit(self):
        self.ouvrir_session(self.client_user)
        response = self.client.post(reverse("abonner", args=[self.client_user.username]))
        self.assertEqual(response.status_code, 400)

    def test_abonnement_et_desabonnement_depuis_profil(self):
        self.ouvrir_session(self.client_user)
        response = self.client.post(reverse("abonner", args=[self.auteur.username]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Abonnement.objects.filter(abonne=self.client_user, suivi=self.auteur).exists())
        response = self.client.post(reverse("desabonner", args=[self.auteur.username]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Abonnement.objects.filter(abonne=self.client_user, suivi=self.auteur).exists())

    def test_recherche_amis_par_q_renvoie_une_404_meme_si_le_membre_existe(self):
        for username in (self.auteur.username, "bless"):
            for authenticated in (False, True):
                if authenticated:
                    self.ouvrir_session(self.client_user)
                else:
                    self.client.logout()
                response = self.client.get(reverse("amis"), {"q": username})
                self.assertEqual(response.status_code, 404)
                self.assertContains(response, "Page introuvable", status_code=404)

    def test_page_amis_affiche_tous_les_comptes_actifs(self):
        autre = Utilisateur.objects.create(
            username="autre_membre",
            email="autre@example.com",
            role=Utilisateur.ROLE_CLIENT,
        )
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("amis"))
        self.assertContains(response, self.auteur.username)
        self.assertContains(response, autre.username)
        self.assertNotIn(self.client_user, response.context["page"].object_list)

    def test_parametres_affichent_leur_contenu(self):
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("parametres"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Paramètres")
        self.assertContains(response, "Mot de passe")
        self.assertContains(response, "Sessions actives")
        self.assertContains(response, "Supprimer définitivement")
        sessions = self.client.get(reverse("mes_sessions"))
        self.assertEqual(sessions.status_code, 200)
        self.assertContains(sessions, "Appareils connectés")

    def test_impossible_de_deconnecter_une_session_d_un_autre_compte(self):
        from django.contrib.sessions.backends.db import SessionStore
        from django.contrib.sessions.models import Session

        self.ouvrir_session(self.client_user)
        other_session = SessionStore()
        other_session["user_id"] = self.auteur.pk
        other_session.create()

        response = self.client.post(
            reverse("deconnecter_session", args=[other_session.session_key]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Session.objects.filter(session_key=other_session.session_key).exists())

    def test_liste_blocages_et_deblocage(self):
        Blocage.objects.create(bloqueur=self.client_user, bloque=self.auteur)
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("blocages_liste"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.auteur.username)
        self.assertContains(response, "Débloquer")

        response = self.client.post(
            reverse("debloquer_utilisateur", args=[self.auteur.username]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Blocage.objects.filter(bloqueur=self.client_user, bloque=self.auteur).exists())
        self.assertContains(self.client.get(reverse("blocages_liste")), "Aucun utilisateur bloqué")

    def test_creation_groupe_est_ouverte_depuis_le_bouton_nouveau(self):
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("conversation_creer_groupe"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Créer le groupe")

        response = self.client.post(reverse("conversation_creer_groupe"), {
            "titre": "Equipe de test",
            "participants": [self.auteur.username],
        }, follow=True)
        self.assertEqual(response.status_code, 200)
        conversation = Conversation.objects.get(type=Conversation.TYPE_GROUPE)
        self.assertEqual(conversation.titre, "Equipe de test")
        self.assertEqual(conversation.participants.count(), 2)
        self.assertEqual(response.context["conversations"][0].nom_affiche, "Equipe de test")

    def test_nouvelle_conversation_privee_affiche_le_nom_de_l_utilisateur(self):
        self.ouvrir_session(self.client_user)
        response = self.client.post(
            reverse("conversation_creer_privee"),
            {"username": self.auteur.username},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["conversations"][0].nom_affiche, self.auteur.username)

    def test_likes_et_commentaires_reels_repondent_en_ajax(self):
        reel = Reel.objects.create(auteur=self.auteur, video="reels/test.mp4")
        self.client_user.photo_profil = "profils/test.jpg"
        self.client_user.save(update_fields=["photo_profil"])
        self.ouvrir_session(self.client_user)

        like_response = self.client.post(
            reverse("reel_liker", args=[reel.pk]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(like_response.status_code, 200)
        self.assertTrue(like_response.json()["aime"])
        self.assertEqual(like_response.json()["nombre_likes"], 1)
        self.assertTrue(LikeReel.objects.filter(reel=reel, utilisateur=self.client_user).exists())

        comment_response = self.client.post(
            reverse("reel_commenter", args=[reel.pk]),
            {"texte": "Beau Reel"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(comment_response.status_code, 200)
        self.assertEqual(comment_response.json()["texte"], "Beau Reel")
        self.assertEqual(comment_response.json()["reel_id"], reel.pk)
        self.assertTrue(comment_response.json()["photo_profil"].endswith("profils/test.jpg"))
        self.assertEqual(comment_response.json()["total"], 1)
        self.assertTrue(CommentaireReel.objects.filter(reel=reel, auteur=self.client_user).exists())
        reels_page = self.client.get(reverse("reels"))
        self.assertContains(reels_page, 'class="reel-like-form"')
        self.assertContains(reels_page, f'data-reel-id="{reel.pk}"')
        self.assertContains(reels_page, "Beau Reel")

    def test_commentaires_reels_peuvent_recevoir_une_reponse_et_etre_supprimes(self):
        reel = Reel.objects.create(auteur=self.auteur, video="reels/thread.mp4")
        self.ouvrir_session(self.client_user)
        parent_response = self.client.post(
            reverse("reel_commenter", args=[reel.pk]),
            {"texte": "Commentaire parent"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        parent_id = parent_response.json()["id"]

        self.ouvrir_session(self.auteur)
        reply_response = self.client.post(
            reverse("reel_commenter", args=[reel.pk]),
            {"texte": "Réponse", "parent_id": parent_id},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(reply_response.status_code, 200)
        self.assertEqual(reply_response.json()["parent_id"], parent_id)
        reply_id = reply_response.json()["id"]

        reels_page = self.client.get(reverse("reels"))
        self.assertContains(reels_page, "Commentaire parent")
        self.assertContains(reels_page, "Réponse")
        self.assertContains(reels_page, "Répondre")
        self.assertContains(reels_page, "aria-expanded=\"false\"")
        self.assertContains(reels_page, 'placeholder="Écrire un commentaire..."')
        self.assertRegex(
            reels_page.content.decode(),
            rf'<dialog class="reel-comments-dialog"[^>]*id="reel-comment-dialog-{reel.pk}"',
        )

        forbidden = self.client.post(
            reverse("reel_commentaire_supprimer", args=[parent_id]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(forbidden.status_code, 404)

        self.ouvrir_session(self.client_user)
        owner_page = self.client.get(reverse("reels")).content.decode()
        reply_button = owner_page.index(f'data-target="reel-reply-form-{parent_id}"')
        delete_button = owner_page.index(f'action="/reels/commentaire/{parent_id}/supprimer/"')
        self.assertLess(reply_button, delete_button)

        parent_delete = self.client.post(
            reverse("reel_commentaire_supprimer", args=[parent_id]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertTrue(parent_delete.json()["conserve_pour_reponses"])
        parent = CommentaireReel.objects.get(pk=parent_id)
        self.assertTrue(parent.est_supprime)
        self.assertTrue(CommentaireReel.objects.filter(pk=reply_id).exists())

        self.ouvrir_session(self.auteur)
        reply_delete = self.client.post(
            reverse("reel_commentaire_supprimer", args=[reply_id]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(reply_delete.json()["total"], 0)
        self.assertFalse(CommentaireReel.objects.filter(pk__in=[parent_id, reply_id]).exists())

    def test_commentaires_reels_affichent_les_reponses_imbriquees_dans_la_modale(self):
        reel = Reel.objects.create(auteur=self.auteur, video="reels/nested.mp4")
        self.ouvrir_session(self.client_user)
        parent = self.client.post(
            reverse("reel_commenter", args=[reel.pk]),
            {"texte": "Racine"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        ).json()

        self.ouvrir_session(self.auteur)
        reply = self.client.post(
            reverse("reel_commenter", args=[reel.pk]),
            {"texte": "Réponse niveau 1", "parent_id": parent["id"]},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        ).json()

        self.ouvrir_session(self.client_user)
        grandchild = self.client.post(
            reverse("reel_commenter", args=[reel.pk]),
            {"texte": "Réponse niveau 2", "parent_id": reply["id"]},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        ).json()
        self.assertEqual(grandchild["parent_id"], reply["id"])

        page = self.client.get(reverse("reels"))
        self.assertContains(page, 'data-parent-id="{}"'.format(reply["id"]))
        self.assertContains(page, "Racine")
        self.assertContains(page, "Réponse niveau 1")
        self.assertContains(page, "Réponse niveau 2")

    def test_recherche_ajax_retourne_des_utilisateurs_pour_groupes(self):
        self.ouvrir_session(self.client_user)
        response = self.client.get(
            reverse("recherche_utilisateurs"),
            {"q": "auteur"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["results"], [{"username": self.auteur.username}])

    def test_envoi_et_lecture_d_un_message_vocal(self):
        conversation = Conversation.objects.create(createur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.auteur)
        self.ouvrir_session(self.client_user)

        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            upload = SimpleUploadedFile(
                "note.webm",
                b"audio test",
                content_type="audio/webm;codecs=opus",
            )
            response = self.client.post(
                reverse("vocal_envoyer", args=[conversation.pk]),
                {"audio": upload, "duree": "3"},
            )
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertEqual(data["type"], Message.TYPE_VOCAL)
            self.assertEqual(data["duree"], 3)

            recent = self.client.get(reverse("conversation_messages_recents", args=[conversation.pk]))
            self.assertEqual(recent.json()["items"][0]["vocal_id"], data["vocal_id"])
            stream = self.client.get(reverse("vocal_stream", args=[data["vocal_id"]]))
            self.assertEqual(stream.status_code, 200)
            stream.close()

    def test_envoi_piece_jointe_lecture_partielle_et_controle_acces(self):
        conversation = Conversation.objects.create(createur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.auteur)
        self.ouvrir_session(self.client_user)

        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            upload = SimpleUploadedFile(
                "notes.txt",
                b"contenu de test",
                content_type="text/plain",
            )
            response = self.client.post(
                reverse("message_envoyer", args=[conversation.pk]),
                {"texte": "Voici le document", "attachments": upload},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertEqual(data["texte"], "Voici le document")
            self.assertEqual(len(data["pieces_jointes"]), 1)

            piece = PieceJointe.objects.get(pk=data["pieces_jointes"][0]["id"])
            url = reverse("message_piece_jointe", args=[piece.pk])
            download = self.client.get(url)
            self.assertEqual(download.status_code, 200)
            self.assertEqual(b"".join(download.streaming_content), b"contenu de test")
            download.close()

            partial = self.client.get(url, HTTP_RANGE="bytes=0-6")
            self.assertEqual(partial.status_code, 206)
            self.assertEqual(b"".join(partial.streaming_content), b"contenu")
            self.assertEqual(partial["Content-Range"], "bytes 0-6/15")
            partial.close()

            recent = self.client.get(reverse("conversation_messages_recents", args=[conversation.pk]))
            self.assertEqual(recent.json()["items"][0]["pieces_jointes"][0]["id"], piece.pk)
            page = self.client.get(reverse("conversation_detail", args=[conversation.pk]))
            self.assertContains(page, f'href="{url}"')
            self.assertContains(page, "notes.txt")

            outsider = Utilisateur.objects.create(
                username="intrus",
                email="intrus@example.com",
                role=Utilisateur.ROLE_CLIENT,
            )
            self.ouvrir_session(outsider)
            denied = self.client.get(url)
            self.assertEqual(denied.status_code, 404)

    def test_envoi_piece_jointe_refuse_type_non_autorise(self):
        conversation = Conversation.objects.create(createur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.client_user)
        self.ouvrir_session(self.client_user)
        upload = SimpleUploadedFile("script.exe", b"not allowed", content_type="application/octet-stream")
        response = self.client.post(
            reverse("message_envoyer", args=[conversation.pk]),
            {"attachments": upload},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Message.objects.filter(conversation=conversation).count(), 0)

    def test_membre_peut_modifier_un_message_et_y_repondre(self):
        conversation = Conversation.objects.create(createur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.auteur)
        original = Message.objects.create(
            conversation=conversation,
            expediteur=self.auteur,
            contenu="Ancien texte",
        )
        self.ouvrir_session(self.client_user)

        edited = self.client.post(
            reverse("message_modifier", args=[conversation.pk, original.pk]),
            {"texte": "Texte corrigé"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(edited.status_code, 200)
        original.refresh_from_db()
        self.assertEqual(original.contenu, "Texte corrigé")
        self.assertTrue(original.est_modifie)
        self.assertEqual(original.expediteur, self.auteur)

        updates = self.client.get(
            reverse("conversation_messages_recents", args=[conversation.pk]),
            {
                "after": original.pk,
                "modified_after": (timezone.now() - timedelta(minutes=1)).isoformat(),
            },
        )
        self.assertEqual(updates.status_code, 200)
        self.assertEqual(updates.json()["modified"][0]["texte"], "Texte corrigé")

        reply = self.client.post(
            reverse("message_envoyer", args=[conversation.pk]),
            {"texte": "Ma réponse", "reply_to": str(original.pk)},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(reply.status_code, 200)
        message = Message.objects.get(pk=reply.json()["id"])
        self.assertEqual(message.reponse_a, original)
        self.assertEqual(reply.json()["reponse_a"]["texte"], "Texte corrigé")

        outsider = Utilisateur.objects.create(
            username="membre_exterieur",
            email="membre_exterieur@example.com",
            role=Utilisateur.ROLE_CLIENT,
        )
        self.ouvrir_session(outsider)
        denied = self.client.post(
            reverse("message_modifier", args=[conversation.pk, original.pk]),
            {"texte": "Tentative externe"},
        )
        self.assertEqual(denied.status_code, 404)

    def test_transfert_copie_piece_jointe_et_message_vocal_dans_une_autre_conversation(self):
        source = Conversation.objects.create(createur=self.client_user)
        destination = Conversation.objects.create(createur=self.client_user)
        for conversation in (source, destination):
            ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.client_user)
            ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.auteur)
        self.ouvrir_session(self.client_user)

        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            piece_path = default_storage.save("messages/source.txt", ContentFile(b"document transfere"))
            original = Message.objects.create(
                conversation=source,
                expediteur=self.auteur,
                type=Message.TYPE_FICHIER,
                contenu="Lis ce document",
            )
            piece = PieceJointe.objects.create(
                message=original,
                chemin=piece_path,
                nom_original="source.txt",
                mime="text/plain",
                taille_octets=18,
            )
            transfer = self.client.post(
                reverse("message_transfere", args=[source.pk, original.pk]),
                {"conversation_id": str(destination.pk)},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(transfer.status_code, 200)
            copied = Message.objects.get(pk=transfer.json()["id"])
            self.assertEqual(copied.transfere_de, original)
            copied_piece = copied.pieces_jointes.get()
            self.assertEqual(copied_piece.chemin, piece.chemin)
            download = self.client.get(reverse("message_piece_jointe", args=[copied_piece.pk]))
            self.assertEqual(download.status_code, 200)
            self.assertEqual(b"".join(download.streaming_content), b"document transfere")
            download.close()

            audio_path = default_storage.save("voice/source.webm", ContentFile(b"vocal transfere"))
            original_voice = Message.objects.create(
                conversation=source,
                expediteur=self.auteur,
                type=Message.TYPE_VOCAL,
                contenu="Message vocal",
            )
            MessageVocal.objects.create(
                message=original_voice,
                chemin_audio=audio_path,
                duree_secondes=4,
                mime="audio/webm",
                taille_octets=15,
            )
            voice_transfer = self.client.post(
                reverse("message_transfere", args=[source.pk, original_voice.pk]),
                {"conversation_id": str(destination.pk)},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(voice_transfer.status_code, 200)
            copied_voice = Message.objects.get(pk=voice_transfer.json()["id"])
            self.assertEqual(copied_voice.transfere_de, original_voice)
            self.assertEqual(copied_voice.vocal.chemin_audio, audio_path)
            stream = self.client.get(reverse("vocal_stream", args=[copied_voice.pk]))
            self.assertEqual(stream.status_code, 200)
            stream.close()

    def test_conversation_affiche_saisie_iconique_et_actions_appel(self):
        conversation = Conversation.objects.create(createur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.auteur)
        Message.objects.create(conversation=conversation, expediteur=self.auteur, contenu="Message visible")
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("conversation_detail", args=[conversation.pk]))
        self.assertContains(response, 'aria-label="Envoyer le message"')
        self.assertContains(response, 'data-call-type="audio"')
        self.assertContains(response, 'data-call-type="video"')
        self.assertContains(response, 'data-block-url=')
        self.assertContains(response, 'title="Joindre une image, une vidéo ou un fichier"')
        self.assertContains(response, 'data-message-type="texte"')
        self.assertContains(response, "data-message-edit-template=")
        self.assertContains(response, 'id="message-forward-dialog"')
        compose = response.content.decode().split('<div class="conversation-compose-box">', 1)[1].split("</div>", 1)[0]
        self.assertIn('id="message-attachments"', compose)
        self.assertIn('id="message-voice-button"', compose)
        self.assertNotContains(response, ">Envoyer</button>")

    def test_menu_conversation_et_cinq_fonds_sont_affiches(self):
        conversation = Conversation.objects.create(createur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.auteur)
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("conversation_detail", args=[conversation.pk]))
        self.assertContains(response, 'class="conversation-menu-toggle"')
        self.assertContains(response, "Appel audio")
        self.assertContains(response, "Appel vidéo")
        self.assertContains(response, "Bloquer")
        self.assertContains(response, "Importer depuis mes images")
        for label in ("Classique", "Océan", "Coucher de soleil", "Lavande", "Forêt"):
            self.assertContains(response, label)

    def test_actions_conversation_archive_epingle_et_supprime_pour_soi(self):
        conversation = Conversation.objects.create(createur=self.client_user)
        participant = ParticipantConversation.objects.create(
            conversation=conversation, utilisateur=self.client_user
        )
        ParticipantConversation.objects.create(
            conversation=conversation, utilisateur=self.auteur
        )
        self.ouvrir_session(self.client_user)

        url = reverse("conversation_action", args=[conversation.pk])
        self.assertEqual(self.client.post(url, {"action": "archive"}).status_code, 200)
        participant.refresh_from_db()
        self.assertTrue(participant.est_archivee)
        self.assertNotContains(
            self.client.get(reverse("conversations_liste")), f"/messages/{conversation.pk}/"
        )
        archivees = self.client.get(reverse("conversations_liste"), {"archives": "1"})
        self.assertContains(archivees, f"/messages/{conversation.pk}/")

        self.assertEqual(self.client.post(url, {"action": "unarchive"}).status_code, 200)
        self.assertEqual(self.client.post(url, {"action": "pin"}).status_code, 200)
        participant.refresh_from_db()
        self.assertTrue(participant.est_epinglee)
        self.assertEqual(self.client.post(url, {"action": "delete"}).status_code, 200)
        participant.refresh_from_db()
        self.assertTrue(participant.est_supprimee)
        self.assertFalse(participant.est_epinglee)
        self.assertNotContains(
            self.client.get(reverse("conversations_liste")), f"/messages/{conversation.pk}/"
        )
        self.ouvrir_session(self.auteur)
        self.assertContains(
            self.client.get(reverse("conversations_liste")), f"/messages/{conversation.pk}/"
        )

        conversation.marquer_activite()
        participant.refresh_from_db()
        self.assertFalse(participant.est_supprimee)

    def test_actions_message_epingle_et_suppression_personnelles(self):
        conversation = Conversation.objects.create(createur=self.client_user)
        ParticipantConversation.objects.create(
            conversation=conversation, utilisateur=self.client_user
        )
        ParticipantConversation.objects.create(
            conversation=conversation, utilisateur=self.auteur
        )
        own_message = Message.objects.create(
            conversation=conversation, expediteur=self.client_user, contenu="Message à moi"
        )
        other_message = Message.objects.create(
            conversation=conversation, expediteur=self.auteur, contenu="Message d’autrui"
        )
        reply = Message.objects.create(
            conversation=conversation,
            expediteur=self.auteur,
            contenu="Réponse au message masqué",
            reponse_a=own_message,
        )
        self.ouvrir_session(self.client_user)

        url = reverse(
            "message_action", args=[conversation.pk, own_message.pk]
        )
        self.assertEqual(self.client.post(url, {"action": "pin"}).status_code, 200)
        preference = PreferenceMessage.objects.get(
            message=own_message, utilisateur=self.client_user
        )
        self.assertTrue(preference.est_epingle)
        conversation_page = self.client.get(
            reverse("conversation_detail", args=[conversation.pk])
        )
        self.assertContains(conversation_page, "Épinglé pour toi")
        self.assertContains(conversation_page, 'data-message-pinned="true"')
        self.assertEqual(self.client.post(url, {"action": "delete"}).status_code, 200)
        preference.refresh_from_db()
        self.assertTrue(preference.est_supprime_personnel)
        self.assertNotContains(
            self.client.get(reverse("conversation_detail", args=[conversation.pk])),
            "Message à moi",
        )
        piece = PieceJointe.objects.create(
            message=own_message,
            chemin="introuvable.jpg",
            nom_original="image.jpg",
            mime="image/jpeg",
        )
        self.assertEqual(
            self.client.get(reverse("message_piece_jointe", args=[piece.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("message_modifier", args=[conversation.pk, own_message.pk]),
                {"texte": "Modification"},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("message_transfere", args=[conversation.pk, own_message.pk]),
                {"conversation_id": conversation.pk},
            ).status_code,
            404,
        )
        hidden_voice = Message.objects.create(
            conversation=conversation,
            expediteur=self.client_user,
            type=Message.TYPE_VOCAL,
        )
        MessageVocal.objects.create(message=hidden_voice, chemin_audio="introuvable.ogg")
        PreferenceMessage.objects.create(
            message=hidden_voice,
            utilisateur=self.client_user,
            est_supprime_personnel=True,
        )
        self.assertEqual(
            self.client.get(reverse("vocal_stream", args=[hidden_voice.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("vocal_marquer_ecoute", args=[hidden_voice.pk]),
                {"position": "3"},
            ).status_code,
            404,
        )
        hidden_reply = self.client.post(
            reverse("message_envoyer", args=[conversation.pk]),
            {"texte": "Tentative de réponse", "reply_to": own_message.pk},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(hidden_reply.status_code, 400)
        delete_for_me = self.client.post(
            reverse("message_action", args=[conversation.pk, other_message.pk]),
            {"action": "delete"},
        )
        self.assertEqual(delete_for_me.status_code, 200)
        self.assertTrue(
            PreferenceMessage.objects.filter(
                message=other_message,
                utilisateur=self.client_user,
                est_supprime_personnel=True,
            ).exists()
        )
        recent = self.client.get(
            reverse("conversation_messages_recents", args=[conversation.pk])
        )
        recent_items = recent.json()["items"]
        self.assertNotIn(own_message.pk, [item["id"] for item in recent_items])
        self.assertNotIn(other_message.pk, [item["id"] for item in recent_items])
        reply_item = next(item for item in recent_items if item["id"] == reply.pk)
        self.assertIsNone(reply_item["reponse_a"])

        self.ouvrir_session(self.auteur)
        author_page = self.client.get(reverse("conversation_detail", args=[conversation.pk]))
        self.assertContains(author_page, "Message à moi")
        self.assertContains(author_page, "Message d’autrui")
        own_message.refresh_from_db()
        self.assertFalse(own_message.est_supprime)

    def test_suppression_globale_est_reservee_a_l_auteur_et_cache_les_pieces_jointes(self):
        conversation = Conversation.objects.create(createur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.auteur)
        own_message = Message.objects.create(
            conversation=conversation,
            expediteur=self.client_user,
            contenu="Réponse de story à supprimer",
        )
        piece = PieceJointe.objects.create(
            message=own_message,
            chemin="stories/story.jpg",
            nom_original="Story de auteur.jpg",
            mime="image/jpeg",
        )
        other_message = Message.objects.create(
            conversation=conversation,
            expediteur=self.auteur,
            contenu="Message d’autrui",
        )
        self.ouvrir_session(self.client_user)

        cursor = timezone.now() - timedelta(seconds=1)
        response = self.client.post(
            reverse("message_action", args=[conversation.pk, own_message.pk]),
            {"action": "delete_everyone"},
        )
        self.assertEqual(response.status_code, 200)
        own_message.refresh_from_db()
        self.assertTrue(own_message.est_supprime)
        self.assertEqual(
            self.client.get(reverse("message_piece_jointe", args=[piece.pk])).status_code,
            404,
        )
        self.assertNotContains(
            self.client.get(reverse("conversation_detail", args=[conversation.pk])),
            "Réponse de story à supprimer",
        )
        recent = self.client.get(
            reverse("conversation_messages_recents", args=[conversation.pk]),
            {"after": 0, "modified_after": cursor.isoformat()},
        )
        self.assertIn(own_message.pk, recent.json()["deleted"])

        forbidden = self.client.post(
            reverse("message_action", args=[conversation.pk, other_message.pk]),
            {"action": "delete_everyone"},
        )
        self.assertEqual(forbidden.status_code, 403)
        self.ouvrir_session(self.auteur)
        self.assertNotContains(
            self.client.get(reverse("conversation_detail", args=[conversation.pk])),
            "Réponse de story à supprimer",
        )

    def test_menu_groupe_permet_de_quitter_le_groupe(self):
        groupe = Conversation.objects.create(
            createur=self.client_user,
            type=Conversation.TYPE_GROUPE,
            titre="Groupe de test",
        )
        ParticipantConversation.objects.create(conversation=groupe, utilisateur=self.client_user)
        ParticipantConversation.objects.create(conversation=groupe, utilisateur=self.auteur)
        self.ouvrir_session(self.client_user)

        page = self.client.get(reverse("conversation_detail", args=[groupe.pk]))
        self.assertContains(page, "Quitter le groupe")
        self.assertContains(page, "Thème de la conversation")
        self.assertContains(page, 'data-call-type="audio"')
        self.assertContains(page, 'data-call-type="video"')

        response = self.client.post(
            reverse("groupe_quitter", args=[groupe.pk]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertTrue(
            ParticipantConversation.objects.get(
                conversation=groupe, utilisateur=self.client_user
            ).a_quitte
        )

    def test_fond_conversation_est_persistant_et_prive_a_son_utilisateur(self):
        conversation = Conversation.objects.create(createur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.auteur)
        self.ouvrir_session(self.client_user)

        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            preset = self.client.post(
                reverse("conversation_fond_modifier", args=[conversation.pk]),
                {"fond": PreferenceConversation.FOND_OCEAN},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(preset.status_code, 200)
            self.assertEqual(
                PreferenceConversation.objects.get(
                    conversation=conversation, utilisateur=self.client_user
                ).fond,
                PreferenceConversation.FOND_OCEAN,
            )

            buffer = BytesIO()
            Image.new("RGB", (4, 4), color="navy").save(buffer, format="PNG")
            upload = SimpleUploadedFile(
                "fond.png",
                buffer.getvalue(),
                content_type="image/png",
            )
            custom = self.client.post(
                reverse("conversation_fond_modifier", args=[conversation.pk]),
                {"image": upload},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(custom.status_code, 200)
            preference = PreferenceConversation.objects.get(
                conversation=conversation, utilisateur=self.client_user
            )
            self.assertTrue(preference.image_chemin)

            image_response = self.client.get(
                reverse("conversation_fond_image", args=[conversation.pk])
            )
            self.assertEqual(image_response.status_code, 200)
            image_response.close()

            self.ouvrir_session(self.auteur)
            self.client.get(reverse("conversation_detail", args=[conversation.pk]))
            self.assertEqual(
                self.client.get(reverse("conversation_fond_image", args=[conversation.pk])).status_code,
                404,
            )
            other_preference = PreferenceConversation.objects.get(
                conversation=conversation, utilisateur=self.auteur
            )
            self.assertEqual(other_preference.fond, PreferenceConversation.FOND_CLASSIQUE)
            self.assertFalse(other_preference.image_chemin)

    def test_fil_garde_blocages_et_parametres_dans_le_menu_lateral(self):
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("fil"))
        contenu = response.content.decode()
        self.assertContains(response, 'href="/blocages/" class="feed-menu-item"')
        self.assertContains(response, 'href="/parametres/" class="feed-menu-item"')
        self.assertNotContains(response, 'href="/blocages/" class="nav-link"')
        self.assertNotContains(response, 'href="/parametres/" class="nav-link"')

    def test_etat_appel_est_accessible_en_get(self):
        conversation = Conversation.objects.create(createur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.auteur)
        self.ouvrir_session(self.client_user)
        initiated = self.client.post(
            reverse("appel_initier", args=[conversation.pk]),
            {"type": "audio"},
        )
        self.assertEqual(initiated.status_code, 200)
        status = self.client.get(reverse("appel_etat", args=[initiated.json()["appel_id"]]))
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json()["statut"], "sonne")

    def test_appels_audio_et_video_peuvent_etre_initialises_dans_un_groupe(self):
        membre = Utilisateur(username="membre", email="membre@example.com", role="client")
        membre.set_password("MotDePasseSolide8")
        membre.save()
        groupe = Conversation.objects.create(
            createur=self.client_user,
            type=Conversation.TYPE_GROUPE,
            titre="Groupe d'appels",
        )
        ParticipantConversation.objects.create(conversation=groupe, utilisateur=self.client_user)
        ParticipantConversation.objects.create(conversation=groupe, utilisateur=self.auteur)
        ParticipantConversation.objects.create(conversation=groupe, utilisateur=membre)
        self.ouvrir_session(self.client_user)

        for type_appel in (Appel.TYPE_AUDIO, Appel.TYPE_VIDEO):
            response = self.client.post(
                reverse("appel_initier", args=[groupe.pk]),
                {"type": type_appel},
            )
            self.assertEqual(response.status_code, 200)
            appel = Appel.objects.get(pk=response.json()["appel_id"])
            self.assertEqual(appel.type, type_appel)
            self.assertEqual(
                ParticipantAppel.objects.filter(appel=appel).count(),
                3,
            )
            appel.statut = Appel.STATUT_TERMINE
            appel.save(update_fields=["statut"])

    def test_pages_media_utilisent_des_url_absolues(self):
        self.auteur.photo_profil = "profils/auteur.jpg"
        self.auteur.photo_couverture = "couvertures/auteur.jpg"
        self.auteur.save(update_fields=["photo_profil", "photo_couverture"])
        ImagePublication.objects.create(
            publication=self.publication,
            chemin="publications/test.jpg",
        )
        Story.objects.create(
            auteur=self.auteur,
            chemin_image="stories/test.jpg",
            date_expiration=timezone.now() + timedelta(hours=1),
        )
        Reel.objects.create(auteur=self.auteur, video="reels/test.mp4")
        self.ouvrir_session(self.client_user)

        fil = self.client.get(reverse("fil"))
        self.assertContains(fil, 'const mediaPrefix = "/media/";')
        self.assertContains(fil, "/media/publications/test.jpg")

        profil = self.client.get(reverse("profil", args=[self.auteur.username]))
        self.assertContains(profil, "/media/profils/auteur.jpg")
        self.assertContains(profil, "/media/stories/test.jpg")
        self.assertContains(profil, "/media/reels/test.mp4")

        reels = self.client.get(reverse("reels"))
        self.assertContains(reels, "/media/reels/test.mp4")

    def test_profil_compte_les_amis_et_affiche_toutes_les_publications_avec_medias(self):
        ami = Utilisateur.objects.create(
            username="ami_profile",
            email="ami_profile@example.com",
            role="client",
        )
        Abonnement.objects.create(abonne=self.auteur, suivi=ami)
        Abonnement.objects.create(abonne=ami, suivi=self.auteur)
        for index in range(21):
            Publication.objects.create(auteur=self.auteur, texte=f"Publication profil {index}")
        ImagePublication.objects.create(
            publication=self.publication,
            chemin="publications/profile-photo.jpg",
        )
        VideoPublication.objects.create(
            publication=self.publication,
            chemin="publications/profile-video.mp4",
            mime="video/mp4",
            taille_octets=100,
        )
        self.ouvrir_session(self.client_user)

        response = self.client.get(reverse("profil", args=[self.auteur.username]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["nb_amis"], 1)
        self.assertContains(response, "<strong>1</strong> Amis")
        self.assertContains(response, 'href="#profile-publications"')
        self.assertContains(response, reverse("profil_amis", args=[self.auteur.username]))
        self.assertContains(response, reverse("profil_abonnes", args=[self.auteur.username]))
        self.assertContains(response, reverse("profil_abonnements", args=[self.auteur.username]))
        self.assertContains(response, "Publication de test")
        self.assertContains(response, "/media/publications/profile-photo.jpg")
        self.assertContains(response, "/media/publications/profile-video.mp4")
        self.assertContains(response, 'class="feed-post profile-post"')
        self.assertContains(response, 'class="feed-post-images image-count-1"')
        self.assertContains(response, 'class="feed-post-videos"')
        self.assertEqual(response.content.decode().count('class="feed-post profile-post"'), 22)

    def test_publication_peut_contenir_photo_et_video(self):
        self.ouvrir_session(self.client_user)
        image_buffer = BytesIO()
        Image.new("RGB", (10, 10), color="blue").save(image_buffer, format="JPEG")
        photo = SimpleUploadedFile("photo.jpg", image_buffer.getvalue(), content_type="image/jpeg")
        video = SimpleUploadedFile(
            "clip.mp4",
            b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00",
            content_type="video/mp4",
        )

        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            response = self.client.post(
                reverse("publication_creer"),
                {"texte": "Photo et vidéo", "media": [photo, video]},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(response.status_code, 200)
            publication = Publication.objects.get(pk=response.json()["publication_id"])
            self.assertEqual(publication.images.count(), 1)
            self.assertEqual(publication.videos.count(), 1)
            self.assertTrue(os.path.isfile(os.path.join(media_root, publication.videos.first().chemin)))
            self.assertContains(self.client.get(reverse("fil")), "<video controls")
            profile = self.client.get(reverse("profil", args=[self.client_user.username]))
            self.assertContains(profile, f"/media/{publication.videos.first().chemin}")

    def test_likes_notifient_auteur_et_autres_personnes_ayant_reagi(self):
        autre = Utilisateur.objects.create(
            username="autre_membre",
            email="autre@example.com",
            role=Utilisateur.ROLE_CLIENT,
        )
        Like.objects.create(utilisateur=autre, publication=self.publication)
        self.ouvrir_session(self.client_user)
        response = self.client.post(
            reverse("publication_liker", args=[self.publication.pk]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Notification.objects.filter(
            destinataire=self.auteur,
            emetteur=self.client_user,
            type=Notification.TYPE_LIKE,
        ).exists())
        self.assertTrue(Notification.objects.filter(
            destinataire=autre,
            emetteur=self.client_user,
            type=Notification.TYPE_LIKE,
        ).exists())

    def test_commentaires_notifient_les_autres_personnes_ayant_reagi(self):
        autre = Utilisateur.objects.create(
            username="autre_membre",
            email="autre@example.com",
            role=Utilisateur.ROLE_CLIENT,
        )
        Like.objects.create(utilisateur=autre, publication=self.publication)
        self.ouvrir_session(self.client_user)
        response = self.client.post(
            reverse("commentaire_creer", args=[self.publication.pk]),
            {"texte": "Un commentaire de test"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Notification.objects.filter(
            destinataire=autre,
            emetteur=self.client_user,
            type=Notification.TYPE_COMMENTAIRE,
        ).exists())

    def test_partage_notifie_auteur_et_autres_personnes_ayant_reagi(self):
        autre = Utilisateur.objects.create(
            username="autre_membre",
            email="autre@example.com",
            role=Utilisateur.ROLE_CLIENT,
        )
        self.publication.autoriser_republication = True
        self.publication.save(update_fields=["autoriser_republication"])
        Commentaire.objects.create(
            publication=self.publication,
            auteur=autre,
            texte="J'ai réagi à cette publication",
        )
        self.ouvrir_session(self.client_user)
        response = self.client.post(
            reverse("publication_partager", args=[self.publication.pk]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["url"], f"http://testserver/publication/{self.publication.pk}/")
        self.assertTrue(Notification.objects.filter(
            destinataire=self.auteur,
            type=Notification.TYPE_PARTAGE,
        ).exists())
        self.assertTrue(Notification.objects.filter(
            destinataire=autre,
            type=Notification.TYPE_PARTAGE,
        ).exists())

    def test_demande_amitie_est_notifiee_et_peut_etre_acceptee(self):
        self.ouvrir_session(self.client_user)
        self.client.post(
            reverse("abonner", args=[self.auteur.username]),
            {"demande_amitie": "1"},
        )
        demande = Notification.objects.get(
            destinataire=self.auteur,
            emetteur=self.client_user,
            type=Notification.TYPE_AMITIE,
        )
        self.ouvrir_session(self.auteur)
        response = self.client.get(reverse("notifications_centre"))
        self.assertContains(response, "Accepter")
        self.client.post(reverse("notifications_lu", args=[demande.pk]))
        response = self.client.get(reverse("notifications_centre"))
        self.assertContains(response, "Accepter")
        response = self.client.post(
            reverse("demande_amitie_accepter", args=[demande.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Abonnement.objects.filter(
            abonne=self.auteur,
            suivi=self.client_user,
        ).exists())
        demande.refresh_from_db()
        self.assertTrue(demande.lu)

    def test_page_reels_cache_le_formulaire_derriere_le_bouton_plus(self):
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("reels"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'aria-label="Publier un Reel"')
        self.assertContains(response, '<dialog class="reel-create-dialog"')
        self.assertContains(response, 'id="openReelCreate"')

    def test_flux_reels_affiche_un_lecteur_vertical_avec_commandes(self):
        Reel.objects.create(auteur=self.auteur, video="reels/vertical.mp4")
        self.ouvrir_session(self.client_user)

        response = self.client.get(reverse("reels"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="reel-card reel-slide"')
        self.assertContains(response, "data-reel-slide")
        self.assertContains(response, "autoplay")
        self.assertContains(response, "muted")
        self.assertContains(response, 'class="reel-sound-toggle"')
        self.assertContains(response, 'class="reel-follow-form"')
        self.assertContains(response, "Suivre")
        self.assertContains(response, "data-reel-count")
        self.assertContains(response, 'aria-label="Naviguer entre les Reels"')
        self.assertNotContains(response, 'class="reel-video"\n                                       controls')

    def test_visiteur_redirige_du_fil(self):
        response = self.client.get(reverse("fil"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/connexion/", response["Location"])

    def test_profil_modifier_est_accessible_en_get(self):
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("profil_modifier"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="photo_profil"')

    def test_profil_affiche_les_commandes_camera_seulement_au_proprietaire(self):
        self.ouvrir_session(self.client_user)
        own_profile = self.client.get(reverse("profil", args=[self.client_user.username]))
        self.assertContains(own_profile, "Changer la photo de profil")
        self.assertContains(own_profile, "Modifier la couverture")
        self.assertContains(own_profile, "Ajouter à la story")
        self.assertContains(own_profile, 'href="#profile-reels"')
        self.assertContains(own_profile, "Informations personnelles")
        self.assertNotContains(own_profile, "Retour au fil")
        other_profile = self.client.get(reverse("profil", args=[self.auteur.username]))
        self.assertNotContains(other_profile, "Changer la photo de profil")
        self.assertNotContains(other_profile, "Modifier la couverture")
        self.assertNotContains(other_profile, "Ajouter à la story")

    def test_changer_photo_profil_et_couverture_par_les_commandes_camera(self):
        self.ouvrir_session(self.client_user)
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                for type_photo in ("photo_profil", "photo_couverture"):
                    buffer = BytesIO()
                    Image.new("RGB", (10, 10), color="blue").save(buffer, format="JPEG")
                    image = SimpleUploadedFile(
                        f"{type_photo}.jpg",
                        buffer.getvalue(),
                        content_type="image/jpeg",
                    )
                    response = self.client.post(
                        reverse("profil_photo_modifier"),
                        {"type": type_photo, "image": image},
                        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                    )
                    self.assertEqual(response.status_code, 200)
                    self.client_user.refresh_from_db()
                    chemin = getattr(self.client_user, type_photo)
                    self.assertTrue(chemin)
                    self.assertTrue(os.path.isfile(os.path.join(media_root, chemin)))

    def test_liste_abonnes_et_abonnements(self):
        Abonnement.objects.create(abonne=self.client_user, suivi=self.auteur)
        ami = Utilisateur.objects.create(
            username="ami_relation",
            email="ami_relation@example.com",
            role="client",
        )
        Abonnement.objects.create(abonne=self.auteur, suivi=ami)
        Abonnement.objects.create(abonne=ami, suivi=self.auteur)
        self.ouvrir_session(self.client_user)
        self.assertEqual(self.client.get(reverse("profil_abonnes", args=[self.auteur.username])).status_code, 200)
        self.assertEqual(self.client.get(reverse("profil_abonnements", args=[self.client_user.username])).status_code, 200)
        amis = self.client.get(reverse("profil_amis", args=[self.auteur.username]))
        self.assertEqual(amis.status_code, 200)
        self.assertContains(amis, '<h2 class="friend-name">ami_relation</h2>')
        self.assertContains(amis, 'class="friend-card relation-card"')
        self.assertContains(amis, reverse("conversation_creer_privee"))
        self.assertNotContains(amis, '<h2 class="friend-name">lecteur</h2>')

    def test_signalement_meme_publication_une_seule_fois(self):
        Signalement.objects.create(signaleur=self.client_user, publication=self.publication, motif="spam")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Signalement.objects.create(signaleur=self.client_user, publication=self.publication, motif="autre")

    def test_signalement_exige_exactement_une_cible(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Signalement.objects.create(signaleur=self.client_user, motif="spam")

    def test_polling_messages_refuse_conversation_non_participant(self):
        self.ouvrir_session(self.client_user)
        response = self.client.get("/messages/999999/recents/")
        self.assertEqual(response.status_code, 404)

    def test_ouvrir_conversation_ne_modifie_pas_lecture_par_get(self):
        conversation = Conversation.objects.create(createur=self.client_user)
        p1 = ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.client_user)
        ParticipantConversation.objects.create(conversation=conversation, utilisateur=self.auteur)
        message = Message.objects.create(conversation=conversation, expediteur=self.auteur, contenu="Bonjour")
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("conversation_detail", args=[conversation.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Conversations")
        self.assertContains(response, 'id="conversation-page"')
        self.assertNotContains(response, "Bienvenue dans votre messagerie")
        self.assertContains(response, "Bonjour")
        partial_response = self.client.get(
            reverse("conversation_detail", args=[conversation.pk]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertContains(partial_response, 'id="conversation-page"')
        self.assertNotContains(partial_response, "Conversations")
        list_response = self.client.get(reverse("conversations_liste"))
        self.assertContains(list_response, "Bienvenue dans votre messagerie")
        p1.refresh_from_db()
        self.assertIsNone(p1.dernier_message_lu_id)
        self.client.post(reverse("conversation_marquer_lu", args=[conversation.pk]))
        p1.refresh_from_db()
        self.assertEqual(p1.dernier_message_lu_id, message.pk)

    def test_presence_est_actualisee_par_post_et_pas_par_get(self):
        self.ouvrir_session(self.client_user)
        before = self.client_user.last_seen
        get_response = self.client.get(reverse("presence_heartbeat"))
        self.assertEqual(get_response.status_code, 405)
        self.client_user.refresh_from_db()
        self.assertEqual(self.client_user.last_seen, before)
        post_response = self.client.post(reverse("presence_heartbeat"))
        self.assertEqual(post_response.status_code, 200)
        self.client_user.refresh_from_db()
        self.assertTrue(self.client_user.is_online)

    def test_modification_publication_refusee_a_un_non_proprietaire(self):
        self.ouvrir_session(self.client_user)
        response = self.client.post(reverse("publication_modifier", args=[self.publication.pk]), {"texte": "Tentative"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.publication.texte, "Publication de test")

    def test_signalement_publication_enregistre_et_dedoublement_refuse(self):
        self.ouvrir_session(self.client_user)
        url = reverse("signaler")
        first = self.client.post(url, {"publication_id": self.publication.pk, "motif": "spam"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        second = self.client.post(url, {"publication_id": self.publication.pk, "motif": "autre"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 409)

    def test_story_vue_enregistree_une_seule_fois(self):
        Abonnement.objects.create(abonne=self.client_user, suivi=self.auteur)
        self.ouvrir_session(self.client_user)
        story = Story.objects.create(auteur=self.auteur, chemin_image="stories/test.jpg", legende="Test", date_expiration=timezone.now() + timedelta(hours=1))
        url = reverse("story_marquer_vue", args=[story.pk])
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertEqual(VueStory.objects.filter(story=story, utilisateur=self.client_user).count(), 1)

    def test_reponse_story_cree_un_message_prive_et_notifie_l_auteur(self):
        Abonnement.objects.create(abonne=self.client_user, suivi=self.auteur)
        image_buffer = BytesIO()
        Image.new("RGB", (8, 8), color="blue").save(image_buffer, format="JPEG")
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            story_path = default_storage.save("stories/test.jpg", ContentFile(image_buffer.getvalue()))
            story = Story.objects.create(
                auteur=self.auteur,
                chemin_image=story_path,
                date_expiration=timezone.now() + timedelta(hours=1),
            )
            self.ouvrir_session(self.client_user)
            response = self.client.post(
                reverse("story_repondre", args=[story.pk]),
                {"texte": "Très belle photo !"},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(response.status_code, 200)
            message = Message.objects.get(pk=response.json()["message_id"])
            self.assertEqual(message.contenu, "Très belle photo !")
            self.assertEqual(message.conversation.type, Conversation.TYPE_PRIVE)
            self.assertEqual(
                set(message.conversation.participants.values_list("pk", flat=True)),
                {self.client_user.pk, self.auteur.pk},
            )
            piece = message.pieces_jointes.get()
            self.assertEqual(piece.chemin, story.chemin_image)
            self.assertEqual(piece.mime, "image/jpeg")
            recent = self.client.get(
                reverse("conversation_messages_recents", args=[message.conversation.pk])
            )
            self.assertEqual(len(recent.json()["items"][0]["pieces_jointes"]), 1)
            image_url = reverse("message_piece_jointe", args=[piece.pk])
            conversation_page = self.client.get(
                reverse("conversation_detail", args=[message.conversation.pk])
            )
            self.assertContains(conversation_page, f'src="{image_url}"')
            image_response = self.client.get(reverse("message_piece_jointe", args=[piece.pk]))
            self.assertEqual(image_response.status_code, 200)
            image_response.close()
            self.assertTrue(Notification.objects.filter(
                destinataire=self.auteur,
                emetteur=self.client_user,
                type=Notification.TYPE_MESSAGE,
            ).exists())

    def test_reaction_story_est_envoyee_comme_message_et_reaction_invalide_refusee(self):
        Abonnement.objects.create(abonne=self.client_user, suivi=self.auteur)
        image_buffer = BytesIO()
        Image.new("RGB", (8, 8), color="blue").save(image_buffer, format="JPEG")
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            story_path = default_storage.save("stories/test.jpg", ContentFile(image_buffer.getvalue()))
            story = Story.objects.create(
                auteur=self.auteur,
                chemin_image=story_path,
                date_expiration=timezone.now() + timedelta(hours=1),
            )
            self.ouvrir_session(self.client_user)
            url = reverse("story_repondre", args=[story.pk])
            response = self.client.post(url, {"reaction": "❤️"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(Message.objects.get(pk=response.json()["message_id"]).contenu, "❤️")
            recent = self.client.get(
                reverse(
                    "conversation_messages_recents",
                    args=[response.json()["conversation_id"]],
                )
            )
            self.assertEqual(len(recent.json()["items"][0]["pieces_jointes"]), 1)
            invalid = self.client.post(url, {"reaction": "🚀"})
            self.assertEqual(invalid.status_code, 400)
            self.assertEqual(Message.objects.count(), 1)

    def test_non_abonne_ne_peut_pas_repondre_a_une_story(self):
        story = Story.objects.create(
            auteur=self.auteur,
            chemin_image="stories/privee.jpg",
            date_expiration=timezone.now() + timedelta(hours=1),
        )
        self.ouvrir_session(self.client_user)
        response = self.client.post(reverse("story_repondre", args=[story.pk]), {"reaction": "❤️"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Message.objects.count(), 0)

    def test_story_active_est_listee_pour_soi_et_ses_abonnements(self):
        Abonnement.objects.create(abonne=self.client_user, suivi=self.auteur)
        Abonnement.objects.create(abonne=self.auteur, suivi=self.client_user)
        story_soi = Story.objects.create(
            auteur=self.client_user,
            chemin_image="stories/soi.jpg",
            date_expiration=timezone.now() + timedelta(hours=1),
        )
        story_abonne = Story.objects.create(
            auteur=self.auteur,
            chemin_image="stories/abonne.jpg",
            date_expiration=timezone.now() + timedelta(hours=1),
        )
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("stories_actives"))
        self.assertEqual(response.status_code, 200)
        story_ids = {story["id"] for story in response.json()["stories"]}
        self.assertEqual(story_ids, {story_soi.id, story_abonne.id})
        self.ouvrir_session(self.auteur)
        response = self.client.get(reverse("stories_actives"))
        follower_story_ids = {story["id"] for story in response.json()["stories"]}
        self.assertIn(story_soi.id, follower_story_ids)

    def test_nombre_de_vues_story_visible_uniquement_par_son_auteur(self):
        story = Story.objects.create(
            auteur=self.client_user,
            chemin_image="stories/soi.jpg",
            date_expiration=timezone.now() + timedelta(hours=1),
        )
        VueStory.objects.create(story=story, utilisateur=self.auteur)
        Abonnement.objects.create(abonne=self.auteur, suivi=self.client_user)

        self.ouvrir_session(self.client_user)
        own_story = next(
            item for item in self.client.get(reverse("stories_actives")).json()["stories"]
            if item["id"] == story.pk
        )
        self.assertEqual(own_story["view_count"], 1)

        self.ouvrir_session(self.auteur)
        followed_story = next(
            item for item in self.client.get(reverse("stories_actives")).json()["stories"]
            if item["id"] == story.pk
        )
        self.assertIsNone(followed_story["view_count"])

    def test_creation_story_enregistre_le_fichier_et_retourne_son_identifiant(self):
        buffer = BytesIO()
        Image.new("RGB", (8, 8), color="blue").save(buffer, format="JPEG")
        image = SimpleUploadedFile("story.jpg", buffer.getvalue(), content_type="image/jpeg")
        self.ouvrir_session(self.client_user)
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                response = self.client.post(
                    reverse("story_creer"),
                    {"image": image, "legende": "Un moment"},
                )
                self.assertEqual(response.status_code, 200)
                story = Story.objects.get(pk=response.json()["story_id"])
                self.assertEqual(story.legende, "Un moment")
                self.assertTrue(os.path.isfile(os.path.join(media_root, story.chemin_image)))

    def test_non_abonne_ne_peut_pas_marquer_une_story_vue(self):
        story = Story.objects.create(
            auteur=self.auteur,
            chemin_image="stories/privee.jpg",
            date_expiration=timezone.now() + timedelta(hours=1),
        )
        self.ouvrir_session(self.client_user)
        response = self.client.post(reverse("story_marquer_vue", args=[story.pk]))
        self.assertEqual(response.status_code, 404)

    def test_fil_affiche_un_bouton_story_qui_ouvre_le_formulaire(self):
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("fil"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="story-create-button"')
        self.assertContains(response, "openModal(storyFormModal)")
        self.assertContains(response, 'id="feed-story-modal"')
        self.assertContains(response, 'id="feed-story-reply-form"')
        self.assertContains(response, 'data-story-reaction="❤️"')
        self.assertContains(response, 'data-story-reaction="🥰"')
        self.assertContains(response, 'placeholder="Envoyer un message..."')

    def test_abonne_recoit_notification_nouvelle_publication(self):
        Abonnement.objects.create(abonne=self.client_user, suivi=self.auteur)
        self.ouvrir_session(self.auteur)
        response = self.client.post(reverse("publication_creer"), {"texte": "Nouvelle publication"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Notification.objects.filter(destinataire=self.client_user, type=Notification.TYPE_PUBLICATION).exists())

    def test_detail_publication_accessible_depuis_notification(self):
        self.ouvrir_session(self.client_user)
        response = self.client.get(reverse("publication_detail", args=[self.publication.pk]))
        self.assertEqual(response.status_code, 200)

    def test_ouvrir_notification_la_marque_comme_lue(self):
        self.ouvrir_session(self.client_user)
        notification = Notification.objects.create(
            destinataire=self.client_user, emetteur=self.auteur,
            type=Notification.TYPE_COMMENTAIRE, message="Nouveau commentaire", lien=f"/publication/{self.publication.pk}/",
        )
        response = self.client.post(reverse("notifications_lu", args=[notification.pk]), HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        notification.refresh_from_db()
        self.assertTrue(notification.lu)
        self.assertEqual(response.status_code, 200)

    def test_telechargement_image_refuse_si_auteur_interdit(self):
        self.ouvrir_session(self.client_user)
        image = ImagePublication.objects.create(publication=self.publication, chemin="publications/image-test.jpg", ordre=0)
        response = self.client.get(reverse("image_telecharger", args=[self.publication.pk, image.pk]))
        self.assertEqual(response.status_code, 404)

    def test_presence_expire_apres_cinq_minutes(self):
        self.client_user.is_online = True
        self.client_user.last_seen = timezone.now() - timedelta(minutes=6)
        self.client_user.save(update_fields=["is_online", "last_seen"])
        self.assertFalse(self.client_user.est_en_ligne)


class AdminAccessTests(TestCase):
    def setUp(self):
        self.admin = Utilisateur(username="admin", email="admin@example.com", role="admin")
        self.admin.set_password("MotDePasseAdminSolide2026")
        self.admin.save()
        self.client_user = Utilisateur(username="membre", email="membre@example.com", role="client")
        self.client_user.set_password("MotDePasseSolide8")
        self.client_user.save()

    def test_client_ne_peut_pas_ouvrir_admin(self):
        session = self.client.session
        session["user_id"] = self.client_user.pk
        session.save()
        response = self.client.get(reverse("admin_dashboard"))
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "Page introuvable", status_code=404)

    def test_admin_sans_session_admin_distincte_refuse(self):
        session = self.client.session
        session["user_id"] = self.admin.pk
        session.save()
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 404)

    def test_admin_ne_peut_pas_se_connecter_comme_client(self):
        response = self.client.post(reverse("connexion"), {"username": "admin", "password": "MotDePasseAdminSolide2026"})
        self.assertEqual(response.status_code, 403)

    def test_six_tentatives_echouees_bloquent_la_connexion(self):
        for _ in range(5):
            response = self.client.post(reverse("connexion"), {"username": self.client_user.username, "password": "mauvais-mot-de-passe"})
            self.assertEqual(response.status_code, 400)
        blocked = self.client.post(reverse("connexion"), {"username": self.client_user.username, "password": "mauvais-mot-de-passe"})
        self.assertEqual(blocked.status_code, 429)

    def test_admin_connecte_accede_au_tableau_de_bord(self):
        session = self.client.session
        session["user_id"] = self.admin.pk
        session["admin_authenticated"] = True
        session["admin_last_activity"] = timezone.now().timestamp()
        session.save()
        response = self.client.get(reverse("admin_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tableau de bord")

    def test_session_admin_expiree_apres_trente_minutes(self):
        session = self.client.session
        session["user_id"] = self.admin.pk
        session["admin_authenticated"] = True
        session["admin_last_activity"] = (timezone.now() - timedelta(minutes=31)).timestamp()
        session.save()
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 404)

    @override_settings(DEBUG=False)
    def test_anciens_chemins_admin_sont_404(self):
        for path in ("/admin/", "/admin/login/", "/django-admin/", "/administrator/", "/wp-admin/"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 404, path)
            self.assertNotContains(response, "Django administration", status_code=404)

    @override_settings(DEBUG=True)
    def test_chemins_admin_connus_affichent_une_404_personnalisee_en_mode_debug(self):
        for path in ("/admin/", "/admin/login/", "/django-admin/"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 404, path)
            self.assertContains(response, "Page introuvable", status_code=404)
            self.assertNotContains(response, "Django administration", status_code=404)

    @override_settings(DEBUG=True)
    def test_toutes_les_urls_inconnues_affichent_une_404_personnalisee_en_mode_debug(self):
        for path in ("/user", "/client", "/url-inconnue/"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 404, path)
            self.assertContains(response, "Page introuvable", status_code=404)
            self.assertNotContains(response, "URLconf", status_code=404)
            self.assertNotContains(response, "Le chemin actuel", status_code=404)

    def test_csrf_manquant_refuse_un_post(self):
        secure_client = self.client_class(enforce_csrf_checks=True)
        response = secure_client.post("/connexion/", {"username": "admin", "password": "incorrect"})
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "Accès refusé", status_code=403)

    def test_page_400_est_personnalisee(self):
        from .noyau.views import erreur_400

        factory = RequestFactory()
        response_400 = erreur_400(factory.get("/invalid-request/"))

        self.assertEqual(response_400.status_code, 400)
        self.assertContains(response_400, "Requête invalide", status_code=400)

    @override_settings(DEBUG=False, ROOT_URLCONF="ChatBrigi.tests")
    def test_erreur_serveur_en_production_ne_revele_aucune_trace(self):
        test_client = self.client_class(raise_request_exception=False)
        response = test_client.get("/_test-server-error/")

        self.assertEqual(response.status_code, 500)
        self.assertContains(response, "Une erreur est survenue", status_code=500)
        self.assertNotContains(response, "DETAIL_TECHNIQUE_CONFIDENTIEL", status_code=500)
        self.assertNotContains(response, "Traceback", status_code=500)

    def test_admin_utilisateurs_et_journal_audit_rendent_les_pages(self):
        session = self.client.session
        session["user_id"] = self.admin.pk
        session["admin_authenticated"] = True
        session["admin_last_activity"] = timezone.now().timestamp()
        session.save()
        self.assertEqual(self.client.get(reverse("admin_utilisateurs")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin_audit")).status_code, 200)

    def test_export_csv_est_post_et_ne_contient_pas_de_mot_de_passe(self):
        session = self.client.session
        session["user_id"] = self.admin.pk
        session["admin_authenticated"] = True
        session["admin_last_activity"] = timezone.now().timestamp()
        session.save()
        url = reverse("admin_export_users")
        self.assertEqual(self.client.get(url).status_code, 405)
        response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])
        self.assertNotIn("password_hash", response.content.decode("utf-8"))
        self.assertTrue(AuditLog.objects.filter(action="export").exists())

    def test_connexion_admin_distincte(self):
        response = self.client.post(
            reverse("admin_connexion"),
            {"username": "admin", "password": "MotDePasseAdminSolide2026"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.client.session.get("admin_authenticated"))
        self.assertTrue(AuditLog.objects.filter(action="connexion_admin").exists())
