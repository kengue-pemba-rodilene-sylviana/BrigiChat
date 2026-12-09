# Brigi+ Chat — version corrigée

Application web de réseau social développée avec Python 3 et Django 5.2.15 LTS, en architecture MVT. L'interface est écrite en HTML, CSS et JavaScript natif. Les formulaires sont faits à la main : `django.forms`, `ModelForm` et l'administration Django native ne sont pas utilisés.

## Prérequis

- Python 3.10 ou supérieur
- pip et `venv`
- SQLite en développement
- PostgreSQL en production

## Installation locale

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python manage.py migrate
python manage.py check
python manage.py runserver
```

Sous Linux/macOS, activez l'environnement avec `source .venv/bin/activate` et copiez `.env.example` vers `.env` avec `cp .env.example .env`.

Ouvrez `http://127.0.0.1:8000/`. En local, SQLite est créé par les migrations. Le dépôt ne contient volontairement ni base de données réelle, ni médias téléversés, ni environnement virtuel.

## Créer le premier administrateur

Le panneau Django `/admin/` n'est pas installé et les anciens chemins `/admin/`, `/django-admin/`, `/administrator/` et `/wp-admin/` doivent répondre par une page 404 personnalisée.

1. Dans `.env`, choisissez une valeur longue et non devinable pour `BRIGI_ADMIN_PATH`.
2. Créez un compte d'administration depuis le terminal :

```powershell
python manage.py creer_admin --username administrateur --email admin@example.com
```

Le mot de passe est demandé de manière masquée. Il doit contenir au moins 12 caractères. L'accès admin utilise une page et une session distinctes, avec expiration après 30 minutes d'inactivité. Un administrateur ne peut pas publier, aimer ou commenter avec son compte admin.

L'URL locale sera `http://127.0.0.1:8000/<valeur-de-BRIGI_ADMIN_PATH>/connexion/`. Ne partagez pas cette valeur et ne l'ajoutez pas à la navigation publique.

## Variables d'environnement

Les variables sont documentées dans `.env.example`.
Le fichier `.env` est chargé à côté de `manage.py`; si absent, l'application cherche aussi à la racine du dossier parent du workspace.

- `DJANGO_SECRET_KEY` : clé aléatoire privée ; obligatoire en production.
- `DJANGO_DEBUG=False` : obligatoire en production.
- `DJANGO_ALLOWED_HOSTS` : domaines exacts de production, sans wildcard inutile.
- `DJANGO_CSRF_TRUSTED_ORIGINS` : origines HTTPS autorisées si nécessaire.
- `BRIGI_ADMIN_PATH` : segment privé différent du chemin de développement.
- `DATABASE_URL` : URL PostgreSQL en production ; SSL est exigé.
- `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS` : configuration SMTP pour les courriels de réinitialisation.
- `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` : facultatifs pour OAuth Google.

Ne commitez jamais `.env`, les clés, les mots de passe, `db.sqlite3` ou `media/`.

## Connexion Google et réinitialisation par e-mail

1. Dans Google Cloud Console, créez un identifiant OAuth de type **Application Web** et ajoutez l'URI de redirection configurée dans `GOOGLE_REDIRECT_URI` (en local : `http://127.0.0.1:8000/connexion/google/callback/`). Copiez l'identifiant et le secret dans `.env`; ne les publiez pas.
2. Pour Gmail, activez la validation en deux étapes, générez un mot de passe d'application, puis remplacez dans `.env` `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` et `DEFAULT_FROM_EMAIL` par l'adresse Gmail et son mot de passe d'application. L'exemple utilise `smtp.gmail.com:587` avec TLS. Un autre fournisseur SMTP peut être utilisé en ajustant ces variables.
3. Redémarrez Django après avoir modifié `.env`. Le formulaire « Mot de passe oublié » envoie un lien à usage unique, valide 30 minutes. En production, un backend SMTP est sélectionné par défaut et `EMAIL_HOST` doit être renseigné; les erreurs d'envoi ne sont pas ignorées.

## Déploiement

1. Installer les dépendances avec `pip install -r requirements.txt`.
2. Définir `DJANGO_DEBUG=False`, `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `BRIGI_ADMIN_PATH` et `DATABASE_URL` PostgreSQL.
3. Configurer le SMTP, les identifiants OAuth Google et les origines CSRF HTTPS.
4. Exécuter :

```bash
python manage.py migrate
python manage.py check --deploy
python manage.py collectstatic --noinput
python manage.py creer_admin --username administrateur --email admin@example.com
```

5. Servir l'application derrière HTTPS avec un serveur WSGI, par exemple Gunicorn. Configurer également la livraison des fichiers `MEDIA_ROOT` et une sauvegarde régulière de PostgreSQL.

La configuration de production refuse de démarrer si la clé secrète, le domaine, le chemin admin privé ou `DATABASE_URL` PostgreSQL manquent.

## Tests et vérifications

```bash
python manage.py makemigrations --check --dry-run
python manage.py check
python manage.py test ChatBrigi
```

La suite automatisée couvre les accès admin, le CSRF, les autorisations par objet, les likes, les commentaires hiérarchiques, les signalements, les abonnements, les stories, les notifications, la messagerie et les règles de téléchargement. Le rapport d'audit joint indique le résultat de la dernière exécution et les vérifications manuelles qui restent à effectuer.

Sauvegarde de développement :

```bash
python manage.py dumpdata --indent 2 > sauvegarde.json
```

## Icônes et thèmes

L'interface utilise Font Awesome (`fas`/`far`) et des SVG pour les icônes, sans emoji décoratif. Le thème clair est le thème par défaut ; le thème sombre est commutable et mémorisé dans le navigateur.

## Limites connues

Le code métier reste regroupé dans l'application Django `ChatBrigi` avec des modules fonctionnels et des répertoires de gabarits dédiés. Le cahier des charges recommande à terme de séparer réellement `comptes`, `social`, `messagerie`, `notifications`, `administration` et `noyau` en applications Django distinctes. Cette refactorisation n'a pas été faite dans cette livraison pour éviter une réécriture risquée des imports et migrations.

Les éléments explicitement classés Bonus qui restent à développer sont listés dans `AUDIT_CAHIER_DES_CHARGES.md`.
