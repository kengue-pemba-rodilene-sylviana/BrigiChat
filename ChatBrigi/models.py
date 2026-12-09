from django.db import models
from datetime import timedelta
from django.utils import timezone
from django.contrib.auth.hashers import make_password, check_password
from ChatBrigi.noyau.validation import valider_username, valider_email, valider_mot_de_passe


class Utilisateur(models.Model):
    """Utilisateur custom (pas de AbstractUser : on garde la main)."""

    ROLE_VISITEUR = "visiteur"
    ROLE_CLIENT = "client"
    ROLE_ADMIN = "admin"
    ROLE_CHOICES = [
        (ROLE_VISITEUR, "Visiteur"),
        (ROLE_CLIENT, "Client"),
        (ROLE_ADMIN, "Administrateur"),
    ]

    username = models.CharField(max_length=50, unique=True)
    email = models.EmailField(unique=True)
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default=ROLE_CLIENT)

    # Profil
    bio = models.CharField(max_length=500, blank=True)
    ville = models.CharField(max_length=200, blank=True)
    profession = models.CharField(max_length=200, blank=True)
    centres_interet = models.CharField(max_length=200, blank=True)
    lien_externe = models.URLField(max_length=200, blank=True)
    photo_profil = models.CharField(max_length=255, blank=True)  # chemin MEDIA_ROOT
    photo_couverture = models.CharField(max_length=255, blank=True)

    # Statut / sécurité
    is_active = models.BooleanField(default=True)
    is_blocked = models.BooleanField(default=False)
    last_seen = models.DateTimeField(default=timezone.now)
    is_online = models.BooleanField(default=False)

    date_inscription = models.DateTimeField(auto_now_add=True)
    date_modification = models.DateTimeField(auto_now=True)
    
    # OAuth Google
    google_id = models.CharField(max_length=64, blank=True, null=True, unique=True)
    email_verifie = models.BooleanField(default=False)

    # Mot de passe : peut être vide si compte 100% Google
    password_hash = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "comptes_utilisateur"
        indexes = [models.Index(fields=["username"]), models.Index(fields=["email"])]

    # ----- helpers mot de passe -----
    def set_password(self, raw):
        self.password_hash = make_password(raw)

    def check_password(self, raw):
        return check_password(raw, self.password_hash)

    # ----- helpers profil -----
    @property
    def is_admin(self):
        return self.role == self.ROLE_ADMIN

    @property
    def is_client(self):
        return self.role == self.ROLE_CLIENT

    @property
    def est_en_ligne(self):
        return self.is_online and self.is_active and not self.is_blocked and self.last_seen >= timezone.now() - timedelta(minutes=5)

    def marquer_en_ligne(self):
        self.is_online = True
        self.last_seen = timezone.now()
        self.save(update_fields=["is_online", "last_seen"])

    def marquer_hors_ligne(self):
        self.is_online = False
        self.last_seen = timezone.now()
        self.save(update_fields=["is_online", "last_seen"])

    def __str__(self):
        return self.username


class TentativeConnexion(models.Model):
    """Anti-brute-force : 5 échecs / 15 min par compte ou IP."""

    identifiant = models.CharField(max_length=150, db_index=True)  # username ou IP
    nb_echecs = models.PositiveIntegerField(default=0)
    dernier_echec = models.DateTimeField(auto_now=True)
    bloque_jusqua = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "comptes_tentative_connexion"


class PasswordResetToken(models.Model):
    """Jeton à usage unique pour la réinitialisation du mot de passe."""
    utilisateur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="reset_tokens")
    token = models.CharField(max_length=64, unique=True, db_index=True)
    date_creation = models.DateTimeField(auto_now_add=True)
    date_expiration = models.DateTimeField()
    utilise = models.BooleanField(default=False)

    class Meta:
        db_table = "comptes_password_reset_token"
        ordering = ["-date_creation"]

    def est_valide(self):
        from django.utils import timezone
        return not self.utilise and self.date_expiration > timezone.now()
    

class AuditLog(models.Model):
    """Journal d'audit admin (SEC-19)."""

    auteur = models.ForeignKey(Utilisateur, on_delete=models.SET_NULL, null=True)
    action = models.CharField(max_length=100)          # blocage, suppression, export…
    cible_type = models.CharField(max_length=50, blank=True)
    cible_id = models.CharField(max_length=50, blank=True)
    details = models.TextField(blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "comptes_audit_log"
        ordering = ["-date"]

class Publication(models.Model):
    auteur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="publications")
    texte = models.TextField(max_length=2000, blank=True)
    autoriser_telechargement = models.BooleanField(default=False)
    autoriser_republication = models.BooleanField(default=False)
    est_modifiee = models.BooleanField(default=False)
    est_supprimee = models.BooleanField(default=False)
    date_creation = models.DateTimeField(auto_now_add=True)
    date_modification = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "social_publication"
        ordering = ["-date_creation"]


class ImagePublication(models.Model):
    publication = models.ForeignKey(Publication, on_delete=models.CASCADE, related_name="images")
    chemin = models.CharField(max_length=255)
    ordre = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = "social_image_publication"


class VideoPublication(models.Model):
    publication = models.ForeignKey(Publication, on_delete=models.CASCADE, related_name="videos")
    chemin = models.CharField(max_length=255)
    mime = models.CharField(max_length=100)
    taille_octets = models.PositiveBigIntegerField(default=0)
    ordre = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = "social_video_publication"


class Like(models.Model):
    REACTION_LIKE = "like"
    REACTION_LOVE = "love"
    REACTION_HAHA = "haha"
    REACTION_WOW = "wow"
    REACTION_SAD = "sad"
    REACTION_ANGRY = "angry"
    REACTION_CHOICES = [
        (REACTION_LIKE, "J’aime"),
        (REACTION_LOVE, "J’adore"),
        (REACTION_HAHA, "Haha"),
        (REACTION_WOW, "Waouh"),
        (REACTION_SAD, "Triste"),
        (REACTION_ANGRY, "Grr"),
    ]

    utilisateur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE)
    publication = models.ForeignKey(Publication, on_delete=models.CASCADE, related_name="likes")
    reaction = models.CharField(max_length=8, choices=REACTION_CHOICES, default=REACTION_LIKE)
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "social_like"
        constraints = [models.UniqueConstraint(fields=["utilisateur", "publication"], name="uniq_like_user_pub")]


class Commentaire(models.Model):
    publication = models.ForeignKey(Publication, on_delete=models.CASCADE, related_name="commentaires")
    auteur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE)
    parent = models.ForeignKey("self", on_delete=models.CASCADE, null=True, blank=True, related_name="reponses")
    texte = models.TextField(max_length=1000)
    est_supprime = models.BooleanField(default=False)  
    date_creation = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "social_commentaire"
        ordering = ["date_creation"]


class Abonnement(models.Model):
    abonne = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="abonnements")
    suivi = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="abonnes")
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "social_abonnement"
        constraints = [
            models.UniqueConstraint(fields=["abonne", "suivi"], name="uniq_abonnement"),
            models.CheckConstraint(
                condition=~models.Q(abonne=models.F("suivi")),
                name="pas_auto_abonnement"
            ),
        ]


class Story(models.Model):
    auteur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="stories")
    chemin_image = models.CharField(max_length=255)
    legende = models.CharField(max_length=200, blank=True)
    date_creation = models.DateTimeField(auto_now_add=True)
    date_expiration = models.DateTimeField()

    class Meta:
        db_table = "social_story"

    def est_active(self):
        return timezone.now() < self.date_expiration


class VueStory(models.Model):
    story = models.ForeignKey(Story, on_delete=models.CASCADE, related_name="vues")
    utilisateur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE)
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "social_vue_story"
        constraints = [models.UniqueConstraint(fields=["story", "utilisateur"], name="uniq_vue_story")]


class Signalement(models.Model):
    STATUT_EN_ATTENTE = "en_attente"
    STATUT_TRAITE = "traite"
    STATUT_REJETE = "rejete"
    STATUT_CHOICES = [
        (STATUT_EN_ATTENTE, "Non traité"),
        (STATUT_TRAITE, "Traité"),
        (STATUT_REJETE, "Rejeté"),
    ]
    MOTIF_CHOICES = [
        ("spam", "Spam"),
        ("harcelement", "Harcèlement"),
        ("contenu_illicite", "Contenu illicite"),
        ("autre", "Autre"),
    ]

    signaleur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="signalements")
    publication = models.ForeignKey(Publication, on_delete=models.CASCADE, null=True, blank=True)
    commentaire = models.ForeignKey(Commentaire, on_delete=models.CASCADE, null=True, blank=True)
    profil = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, null=True, blank=True, related_name="signalements_profil")
    motif = models.CharField(max_length=30, choices=MOTIF_CHOICES)
    precision = models.CharField(max_length=500, blank=True)
    statut = models.CharField(max_length=20, choices=STATUT_CHOICES, default=STATUT_EN_ATTENTE)
    traite_par = models.ForeignKey(Utilisateur, on_delete=models.SET_NULL, null=True, blank=True, related_name="signalements_traites")
    note_traitement = models.CharField(max_length=500, blank=True)
    date_traitement = models.DateTimeField(null=True, blank=True)
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "social_signalement"
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(fields=["signaleur", "publication"], name="uniq_signalement_publication"),
            models.UniqueConstraint(fields=["signaleur", "commentaire"], name="uniq_signalement_commentaire"),
            models.UniqueConstraint(fields=["signaleur", "profil"], name="uniq_signalement_profil"),
            models.CheckConstraint(
                condition=(
                    models.Q(publication__isnull=False, commentaire__isnull=True, profil__isnull=True)
                    | models.Q(publication__isnull=True, commentaire__isnull=False, profil__isnull=True)
                    | models.Q(publication__isnull=True, commentaire__isnull=True, profil__isnull=False)
                ),
                name="signalement_une_cible",
            ),
        ]

class Notification(models.Model):
    TYPE_LIKE = "like"
    TYPE_COMMENTAIRE = "commentaire"
    TYPE_ABONNEMENT = "abonnement"
    TYPE_PUBLICATION = "publication"
    TYPE_REPONSE = "reponse"
    TYPE_APPEL = "appel"          # nouveau : appel manqué / reçu
    TYPE_MESSAGE = "message"
    TYPE_AMITIE = "amitie"
    TYPE_PARTAGE = "partage"

    TYPE_CHOICES = [
        (TYPE_LIKE, "Like"),
        (TYPE_COMMENTAIRE, "Commentaire"),
        (TYPE_ABONNEMENT, "Abonnement"),
        (TYPE_PUBLICATION, "Publication"),
        (TYPE_REPONSE, "Réponse"),
        (TYPE_APPEL, "Appel"),
        (TYPE_MESSAGE, "Message"),
        (TYPE_AMITIE, "Demande d'amitie"),
        (TYPE_PARTAGE, "Partage"),
    ]

    destinataire = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="notifications")
    emetteur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    message = models.CharField(max_length=255)
    lien = models.CharField(max_length=255, blank=True)
    lu = models.BooleanField(default=False)
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "notifications_notification"
        ordering = ["-date"]

class Conversation(models.Model):
    TYPE_PRIVE = "prive"
    TYPE_GROUPE = "groupe"
    TYPE_CHOICES = [(TYPE_PRIVE, "Privée"), (TYPE_GROUPE, "Groupe")]

    type = models.CharField(max_length=10, choices=TYPE_CHOICES, default=TYPE_PRIVE)
    titre = models.CharField(max_length=150, blank=True)          # groupes uniquement
    createur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="conversations_creees")
    participants = models.ManyToManyField(Utilisateur, through="ParticipantConversation", related_name="conversations")
    date_creation = models.DateTimeField(auto_now_add=True)
    date_derniere_activite = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "messagerie_conversation"
        ordering = ["-date_derniere_activite"]

    def marquer_activite(self):
        self.date_derniere_activite = timezone.now()
        self.save(update_fields=["date_derniere_activite"])
        self.participants_lies.filter(a_quitte=False).update(est_supprimee=False)


class ParticipantConversation(models.Model):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="participants_lies")
    utilisateur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="participations")
    date_ajout = models.DateTimeField(auto_now_add=True)
    dernier_message_lu_id = models.PositiveBigIntegerField(null=True, blank=True)
    est_admin_groupe = models.BooleanField(default=False)
    a_quitte = models.BooleanField(default=False)
    est_archivee = models.BooleanField(default=False)
    est_epinglee = models.BooleanField(default=False)
    est_supprimee = models.BooleanField(default=False)

    class Meta:
        db_table = "messagerie_participant"
        constraints = [
            models.UniqueConstraint(fields=["conversation", "utilisateur"], name="uniq_participant_conversation")
        ]


class PreferenceConversation(models.Model):
    FOND_CLASSIQUE = "classique"
    FOND_OCEAN = "ocean"
    FOND_COUCHER_SOLEIL = "coucher_soleil"
    FOND_LAVANDE = "lavande"
    FOND_FORET = "foret"
    FOND_CHOICES = [
        (FOND_CLASSIQUE, "Classique"),
        (FOND_OCEAN, "Océan"),
        (FOND_COUCHER_SOLEIL, "Coucher de soleil"),
        (FOND_LAVANDE, "Lavande"),
        (FOND_FORET, "Forêt"),
    ]

    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="preferences_fond"
    )
    utilisateur = models.ForeignKey(
        Utilisateur, on_delete=models.CASCADE, related_name="fonds_conversation"
    )
    fond = models.CharField(max_length=20, choices=FOND_CHOICES, default=FOND_CLASSIQUE)
    image_chemin = models.CharField(max_length=255, blank=True)
    image_mime = models.CharField(max_length=30, blank=True)
    modifie_le = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "messagerie_preference_conversation"
        constraints = [
            models.UniqueConstraint(
                fields=["conversation", "utilisateur"],
                name="uniq_user_conv_fond",
            )
        ]


class Message(models.Model):
    TYPE_TEXTE = "texte"
    TYPE_IMAGE = "image"
    TYPE_FICHIER = "fichier"
    TYPE_VOCAL = "vocal"
    TYPE_APPEL = "appel"        # bulle système : « Appel audio manqué », « Appel vidéo terminé »
    TYPE_SYSTEME = "systeme"

    TYPE_CHOICES = [
        (TYPE_TEXTE, "Texte"),
        (TYPE_IMAGE, "Image"),
        (TYPE_FICHIER, "Fichier"),
        (TYPE_VOCAL, "Message vocal"),
        (TYPE_APPEL, "Événement d'appel"),
        (TYPE_SYSTEME, "Système"),
    ]

    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="messages")
    expediteur = models.ForeignKey(Utilisateur, on_delete=models.SET_NULL, null=True, blank=True)
    reponse_a = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="reponses"
    )
    transfere_de = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="transferts"
    )
    type = models.CharField(max_length=10, choices=TYPE_CHOICES, default=TYPE_TEXTE)
    contenu = models.TextField(blank=True)                 # texte ou libellé système
    est_modifie = models.BooleanField(default=False)
    date_modification = models.DateTimeField(null=True, blank=True)
    est_supprime = models.BooleanField(default=False)
    date_envoi = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "messagerie_message"
        ordering = ["date_envoi"]
        indexes = [models.Index(fields=["conversation", "date_envoi"])]

    # Relations vers les extensions (vocal, appel, pièce jointe)
    @property
    def est_vocal(self):
        return self.type == self.TYPE_VOCAL

    @property
    def est_appel(self):
        return self.type == self.TYPE_APPEL


class PreferenceMessage(models.Model):
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="preferences")
    utilisateur = models.ForeignKey(
        Utilisateur, on_delete=models.CASCADE, related_name="preferences_messages"
    )
    est_epingle = models.BooleanField(default=False)
    est_supprime_personnel = models.BooleanField(default=False)
    modifie_le = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "messagerie_preference_message"
        constraints = [
            models.UniqueConstraint(
                fields=["message", "utilisateur"],
                name="uniq_message_preference_utilisateur",
            )
        ]


class PieceJointe(models.Model):
    """Image ou fichier joint à un message (hors vocal, traité séparément)."""
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="pieces_jointes")
    chemin = models.CharField(max_length=255)
    nom_original = models.CharField(max_length=255, blank=True)
    mime = models.CharField(max_length=100, blank=True)
    taille_octets = models.PositiveBigIntegerField(default=0)

    class Meta:
        db_table = "messagerie_piece_jointe"


class MessageLu(models.Model):
    """Accusés de lecture par message (optionnel mais utile)."""
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="lectures")
    utilisateur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE)
    date_lecture = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "messagerie_message_lu"
        constraints = [models.UniqueConstraint(fields=["message", "utilisateur"], name="uniq_message_lu")]


class MessageVocal(models.Model):
    """
    Extension 1‑à‑1 d'un Message de type 'vocal'.
    Un seul message vocal par message.
    """
    message = models.OneToOneField(
        Message, on_delete=models.CASCADE, related_name="vocal", primary_key=True
    )
    chemin_audio = models.CharField(max_length=255)        # ex: media/voice/2026/xx/uuid.webm
    duree_secondes = models.PositiveIntegerField(default=0)  # durée en secondes
    mime = models.CharField(max_length=80, default="audio/webm")
    taille_octets = models.PositiveBigIntegerField(default=0)
    waveform = models.JSONField(null=True, blank=True)     # tableau d'amplitudes pour l'UI
    transcription = models.TextField(blank=True)           # bonus (speech-to-text)
    date_creation = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "messagerie_message_vocal"

    def __str__(self):
        return f"Vocal {self.message_id} ({self.duree_secondes}s)"


class EcouteVocal(models.Model):
    """Suivi d'écoute d'un vocal par un participant (badge « écouté »)."""
    vocal = models.ForeignKey(MessageVocal, on_delete=models.CASCADE, related_name="ecoutes")
    utilisateur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE)
    date_ecoute = models.DateTimeField(auto_now_add=True)
    position_arret = models.FloatField(default=0.0)        # position en secondes

    class Meta:
        db_table = "messagerie_ecoute_vocal"
        constraints = [models.UniqueConstraint(fields=["vocal", "utilisateur"], name="uniq_ecoute_vocal")]
        
class Appel(models.Model):
    """
    Session d'appel audio ou vidéo.
    Créée à l'initiative d'un utilisateur dans une conversation.
    """
    TYPE_AUDIO = "audio"
    TYPE_VIDEO = "video"
    TYPE_CHOICES = [(TYPE_AUDIO, "Audio"), (TYPE_VIDEO, "Vidéo")]

    STATUT_SONNE = "sonne"          # sonnerie en cours
    STATUT_EN_COURS = "en_cours"    # au moins 2 participants connectés
    STATUT_TERMINE = "termine"      # raccroché normalement
    STATUT_MANQUE = "manque"        # personne n'a répondu
    STATUT_REFUSE = "refuse"
    STATUT_ANNULE = "annule"
    STATUT_ECHOUE = "echoue"
    STATUT_CHOICES = [
        (STATUT_SONNE, "Sonne"),
        (STATUT_EN_COURS, "En cours"),
        (STATUT_TERMINE, "Terminé"),
        (STATUT_MANQUE, "Manqué"),
        (STATUT_REFUSE, "Refusé"),
        (STATUT_ANNULE, "Annulé"),
        (STATUT_ECHOUE, "Échoué"),
    ]

    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="appels")
    initiateur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="appels_initiés")
    type = models.CharField(max_length=10, choices=TYPE_CHOICES)
    statut = models.CharField(max_length=20, choices=STATUT_CHOICES, default=STATUT_SONNE)

    # Lien vers le message système qui apparaît dans la conversation (bulle d'appel)
    message_systeme = models.OneToOneField(
        Message, on_delete=models.SET_NULL, null=True, blank=True, related_name="appel"
    )

    date_debut = models.DateTimeField(auto_now_add=True)
    date_sonnerie_fin = models.DateTimeField(null=True, blank=True)   # fin de sonnerie
    date_debut_effective = models.DateTimeField(null=True, blank=True)  # 2e participant connecté
    date_fin = models.DateTimeField(null=True, blank=True)

    duree_secondes = models.PositiveIntegerField(default=0)

    # Chambre SFU / room id pour WebRTC ou serveur de signalisation
    room_id = models.CharField(max_length=64, blank=True, db_index=True)

    class Meta:
        db_table = "messagerie_appel"
        ordering = ["-date_debut"]
        indexes = [models.Index(fields=["conversation", "date_debut"])]

    def marquer_en_cours(self):
        now = timezone.now()
        self.statut = self.STATUT_EN_COURS
        if not self.date_debut_effective:
            self.date_debut_effective = now
        self.save(update_fields=["statut", "date_debut_effective"])

    def terminer(self, statut=None):
        now = timezone.now()
        self.date_fin = now
        self.statut = statut or self.STATUT_TERMINE
        if self.date_debut_effective:
            self.duree_secondes = int((now - self.date_debut_effective).total_seconds())
        self.save(update_fields=["statut", "date_fin", "duree_secondes"])


class ParticipantAppel(models.Model):
    """
    Un enregistrement par personne invitée à l'appel.
    Pour un appel 1‑à‑1 : 2 lignes. Pour un groupe : N lignes.
    """
    STATUT_SONNE = "sonne"
    STATUT_CONNECTE = "connecte"
    STATUT_REFUSE = "refuse"
    STATUT_MANQUE = "manque"
    STATUT_QUITTE = "quitte"
    STATUT_CHOICES = [
        (STATUT_SONNE, "Sonne"),
        (STATUT_CONNECTE, "Connecté"),
        (STATUT_REFUSE, "Refusé"),
        (STATUT_MANQUE, "Manqué"),
        (STATUT_QUITTE, "A quitté"),
    ]

    appel = models.ForeignKey(Appel, on_delete=models.CASCADE, related_name="participants_appel")
    utilisateur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="participations_appels")
    statut = models.CharField(max_length=20, choices=STATUT_CHOICES, default=STATUT_SONNE)

    date_invitation = models.DateTimeField(auto_now_add=True)
    date_connexion = models.DateTimeField(null=True, blank=True)
    date_deconnexion = models.DateTimeField(null=True, blank=True)
    duree_secondes = models.PositiveIntegerField(default=0)

    # WebRTC : chaque participant a son propre peer id / session
    peer_id = models.CharField(max_length=64, blank=True)
    est_initiateur = models.BooleanField(default=False)
    micro_coupe = models.BooleanField(default=False)
    camera_coupee = models.BooleanField(default=False)

    class Meta:
        db_table = "messagerie_participant_appel"
        constraints = [
            models.UniqueConstraint(fields=["appel", "utilisateur"], name="uniq_participant_appel")
        ]

class SignalisationAppel(models.Model):
    """
    Échange WebRTC (offer / answer / ICE) si tu utilises Django Channels ou un polling.
    En MVP sans WebRTC, cette table peut ne pas être utilisée.
    """
    TYPE_OFFER = "offer"
    TYPE_ANSWER = "answer"
    TYPE_ICE = "ice"
    TYPE_CHOICES = [(TYPE_OFFER, "Offer"), (TYPE_ANSWER, "Answer"), (TYPE_ICE, "ICE")]

    appel = models.ForeignKey(Appel, on_delete=models.CASCADE, related_name="signalisation")
    expediteur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="+")
    destinataire = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="+")
    type = models.CharField(max_length=10, choices=TYPE_CHOICES)
    payload = models.JSONField()                     # SDP ou candidat ICE
    date_creation = models.DateTimeField(auto_now_add=True)
    consomme = models.BooleanField(default=False)    # lu par le destinataire

    class Meta:
        db_table = "messagerie_signalisation_appel"
        ordering = ["date_creation"]
        indexes = [models.Index(fields=["appel", "destinataire", "consomme"])]
 
class ExportLog(models.Model):
    TYPE_UTILISATEURS = "utilisateurs"
    TYPE_PUBLICATIONS = "publications"
    TYPE_CHOICES = [
        (TYPE_UTILISATEURS, "Utilisateurs"),
        (TYPE_PUBLICATIONS, "Publications"),
    ]

    admin = models.ForeignKey(Utilisateur, on_delete=models.SET_NULL, null=True)
    type_export = models.CharField(max_length=30, choices=TYPE_CHOICES)
    chemin_fichier = models.CharField(max_length=255, blank=True)
    nb_lignes = models.PositiveIntegerField(default=0)
    ip = models.GenericIPAddressField(null=True, blank=True)
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "administration_export_log"
        ordering = ["date"]
        
  
class Blocage(models.Model):
    """Un utilisateur en bloque un autre. Blocage symétrique (A bloque B → ni A ni B ne se voient)."""
    bloqueur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="blocages_emis")
    bloque = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name="blocages_recus")
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "comptes_blocage"
        constraints = [
            models.UniqueConstraint(fields=["bloqueur", "bloque"], name="uniq_blocage"),
            models.CheckConstraint(
                condition=~models.Q(bloqueur=models.F("bloque")),
                name="pas_auto_blocage",
            ),
        ]      

class Reel(models.Model):
    """Vidéo courte publiée par un utilisateur."""

    auteur = models.ForeignKey(
        Utilisateur,
        on_delete=models.CASCADE,
        related_name="reels"
    )

    # Chemin relatif de la vidéo enregistrée dans MEDIA_ROOT
    video = models.CharField(max_length=255)

    texte = models.TextField(
        max_length=2000,
        blank=True
    )

    date_creation = models.DateTimeField(auto_now_add=True)
    date_modification = models.DateTimeField(auto_now=True)

    est_actif = models.BooleanField(default=True)

    class Meta:
        db_table = "social_reel"
        ordering = ["-date_creation"]
        verbose_name = "Reel"
        verbose_name_plural = "Reels"

    def __str__(self):
        return f"Reel de {self.auteur.username}"


class LikeReel(models.Model):
    """Like attribué à un Reel."""

    reel = models.ForeignKey(
        Reel,
        on_delete=models.CASCADE,
        related_name="likes"
    )

    utilisateur = models.ForeignKey(
        Utilisateur,
        on_delete=models.CASCADE,
        related_name="likes_reels"
    )

    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "social_like_reel"
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(
                fields=["reel", "utilisateur"],
                name="uniq_like_reel_user"
            )
        ]

    def __str__(self):
        return f"{self.utilisateur.username} aime le Reel {self.reel.id}"


class CommentaireReel(models.Model):
    """Commentaire publié sous un Reel."""

    reel = models.ForeignKey(
        Reel,
        on_delete=models.CASCADE,
        related_name="commentaires"
    )

    auteur = models.ForeignKey(
        Utilisateur,
        on_delete=models.CASCADE,
        related_name="commentaires_reels"
    )

    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="reponses",
    )

    texte = models.TextField(max_length=1000)
    est_supprime = models.BooleanField(default=False)

    date_creation = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "social_commentaire_reel"
        ordering = ["date_creation"]
        verbose_name = "Commentaire de Reel"
        verbose_name_plural = "Commentaires de Reels"

    def __str__(self):
        return f"Commentaire de {self.auteur.username} sur le Reel {self.reel.id}"


class RateLimitEvent(models.Model):
    """Événement de limitation de débit partagé entre les processus Django."""
    key = models.CharField(max_length=255, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "noyau_rate_limit_event"
        indexes = [models.Index(fields=["key", "created_at"], name="rate_key_created_idx")]
