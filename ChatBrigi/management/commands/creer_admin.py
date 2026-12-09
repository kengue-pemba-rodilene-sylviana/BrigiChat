from getpass import getpass
from django.core.management.base import BaseCommand, CommandError
from ChatBrigi.models import Utilisateur
from ChatBrigi.noyau.validation import valider_username, valider_email, valider_mot_de_passe


class Command(BaseCommand):
    help = "Crée un compte administrateur Brigi+ Chat (jamais via l'inscription publique)."

    def add_arguments(self, parser):
        parser.add_argument("--username")
        parser.add_argument("--email")

    def handle(self, *args, **options):
        username = (options.get("username") or input("Nom d'utilisateur admin : ")).strip()
        email = (options.get("email") or input("E-mail admin : ")).strip().lower()
        password = getpass("Mot de passe admin (12 caractères minimum) : ")
        error = valider_username(username) or valider_email(email) or valider_mot_de_passe(password, role="admin")
        if error:
            raise CommandError(error)
        if username.lower() in password.lower():
            raise CommandError("Le mot de passe ne doit pas contenir le nom d'utilisateur.")
        if Utilisateur.objects.filter(username__iexact=username).exists():
            raise CommandError("Ce nom d'utilisateur existe déjà.")
        if Utilisateur.objects.filter(email=email).exists():
            raise CommandError("Cet e-mail existe déjà.")
        user = Utilisateur(username=username, email=email, role=Utilisateur.ROLE_ADMIN)
        user.set_password(password)
        user.save()
        self.stdout.write(self.style.SUCCESS(f"Compte administrateur {username} créé."))
