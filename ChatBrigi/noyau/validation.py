# noyau/validation.py
import re

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{3,50}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}$")
MDP_COURANTS = {"12345678", "password", "azertyui", "qwertyui", "motdepasse"}


def valider_username(v):
    if not USERNAME_RE.match(v or ""):
        return "Nom d'utilisateur invalide (3–50 caractères alphanumériques)."
    return None


def valider_email(v):
    if not EMAIL_RE.match(v or ""):
        return "Adresse e-mail invalide."
    return None


def valider_mot_de_passe(v, role="client"):
    min_len = 12 if role == "admin" else 8
    if not v or len(v) < min_len:
        return f"Mot de passe trop court ({min_len} caractères minimum)."
    if v.lower() in MDP_COURANTS:
        return "Mot de passe trop courant."
    return None


def valider_publication(texte, images, videos=None):
    texte = (texte or "").strip()
    videos = videos or []
    if not texte and not images and not videos:
        return "Publication vide."
    if len(texte) > 2000:
        return "Texte trop long (2000 caractères max)."
    if len(images) + len(videos) > 4:
        return "Maximum 4 photos et vidéos par publication."
    return None


def valider_video_publication(fichier, max_octets=100 * 1024 * 1024):
    extension = (fichier.name.rsplit(".", 1)[-1] if "." in fichier.name else "").lower()
    mime = (fichier.content_type or "").split(";", 1)[0].strip().lower()
    types = {
        "mp4": {"video/mp4", "video/x-m4v"},
        "m4v": {"video/mp4", "video/x-m4v"},
        "webm": {"video/webm"},
        "mov": {"video/quicktime"},
    }
    if extension not in types or mime not in types[extension]:
        return "Format vidéo non pris en charge. Utilisez MP4, WebM ou MOV."
    if fichier.size > max_octets:
        return f"La vidéo ne doit pas dépasser {max_octets // (1024 * 1024)} Mo."

    position = fichier.tell()
    signature = fichier.read(12)
    fichier.seek(position)
    if extension == "webm":
        valide = signature.startswith(b"\x1a\x45\xdf\xa3")
    else:
        valide = len(signature) >= 8 and signature[4:8] == b"ftyp"
    if not valide:
        return "Le fichier envoyé n'est pas une vidéo valide."
    return None


def valider_commentaire(texte):
    texte = (texte or "").strip()
    if not texte:
        return "Commentaire vide."
    if len(texte) > 1000:
        return "Commentaire trop long (1000 caractères max)."
    return None


def valider_message_texte(texte):
    texte = (texte or "").strip()
    if not texte:
        return "Message vide."
    if len(texte) > 1000:
        return "Message trop long (1000 caractères maximum)."
    return None


def valider_fichier_vocal(fichier, max_octets, mimes):
    mime = (fichier.content_type or "").split(";", 1)[0].strip().lower()
    if mime not in mimes:
        return "Format audio non supporté."
    if fichier.size > max_octets:
        return f"Fichier trop volumineux (max {max_octets // (1024*1024)} Mo)."
    # TODO : vérifier la signature binaire réelle du fichier (SEC-13)
    return None


def valider_image(fichier, max_octets=2*1024*1024):
    """Valide la taille et le contenu réel JPG/PNG (SEC-13), pas seulement le MIME."""
    if fichier.size > max_octets:
        return "Image trop lourde (2 Mo max)."
    try:
        from PIL import Image
        position = fichier.tell()
        image = Image.open(fichier)
        if image.format not in ("JPEG", "PNG"):
            fichier.seek(position)
            return "Format d'image non supporté (JPG/PNG)."
        image.verify()
        fichier.seek(position)
    except Exception:
        try:
            fichier.seek(0)
        except Exception:
            pass
        return "Le fichier envoyé n'est pas une image JPG ou PNG valide."
    return None

def valider_confirmation_mdp(mdp, mdp2):
    if not mdp2:
        return "Confirmation requise."
    if mdp != mdp2:
        return "Les mots de passe ne correspondent pas."
    return None


def valider_username_ou_email(v):
    """Champ unique du formulaire de mot de passe oublié."""
    v = (v or "").strip()
    if not v:
        return "Identifiant requis."
    if "@" in v:
        return valider_email(v)
    return valider_username(v)


def erreurs_vers_dict(erreurs):
    """
    Convertit les erreurs de validation Django en dictionnaire.
    """
    resultat = {}

    if hasattr(erreurs, "message_dict"):
        for champ, messages in erreurs.message_dict.items():
            resultat[champ] = messages
    elif hasattr(erreurs, "messages"):
        resultat["erreur"] = erreurs.messages
    else:
        resultat["erreur"] = [str(erreurs)]

    return resultat