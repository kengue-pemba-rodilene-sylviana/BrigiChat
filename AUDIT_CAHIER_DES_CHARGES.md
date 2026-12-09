# Rapport d'audit — Brigi+ Chat

**Référence fonctionnelle :** Cahier des charges Brigi+ Chat, version 2.0, novembre 2026. Les critères de recette et la pondération sont notamment détaillés aux pages 15–17.  
**Objet audité :** archive `BrigiChat (2).zip` et cahier des charges fournis dans la conversation.  
**Livraison :** code corrigé, migrations et tests automatisés.

## 1. Diagnostic initial

Les problèmes et écarts relevés dans le projet initial étaient principalement les suivants :

- Plusieurs vues et gabarits n'étaient pas alignés : la modification du profil n'acceptait pas le chargement initial en GET, certaines pages utilisaient des chemins d'images incompatibles avec les champs texte qui stockent les chemins de fichiers, et plusieurs actions renvoyaient du JSON même lorsqu'elles étaient soumises comme des formulaires HTML classiques.
- La limite des messages dépassait la limite de 1 000 caractères du cahier des charges.
- Le suivi de présence et la lecture des messages/notifications n'étaient pas cohérents avec les contraintes de sécurité : certaines opérations modifiaient l'état lors d'une requête GET.
- Les contrôles d'accès et les règles métier n'étaient pas homogènes sur tous les points d'entrée : téléchargement d'image, accès à une conversation, signalement, rôles client/admin et actions de modération.
- Les signalements, les listes d'abonnés/abonnements, les compteurs de messages non lus par conversation et plusieurs interactions de profil n'étaient pas complètement reliés à leur interface.
- Les choix de thème n'étaient pas uniformes entre les pages principales, les pages d'authentification et les pages d'erreur.
- Des gabarits conservaient des références de fichiers `.url` qui ne correspondaient pas aux champs de chemin utilisés par les modèles.
- L'interface utilisait des glyphes comme substituts d'icônes. Ils ont été remplacés par Font Awesome et des SVG lorsque nécessaire.

## 2. Corrections appliquées

### Sécurité et administration

- Administration Django native non installée et non routée. Les chemins standards interdits répondent en 404 ; l'administration personnalisée est montée sur `BRIGI_ADMIN_PATH`, fourni par l'environnement.
- Connexion admin distincte, rôle vérifié côté serveur, session admin séparée et expiration après 30 minutes d'inactivité. Un compte admin ne peut pas utiliser les fonctions client.
- Protection contre les tentatives répétées de connexion : blocage après cinq échecs pendant 15 minutes, par compte et par IP.
- Mots de passe hachés avec les fonctions Django, minimum de 8 caractères pour un client et 12 pour un administrateur, avec contrôle de proximité du nom d'utilisateur.
- Cookies de session sécurisés en production, rotation de session à la connexion, CSRF sur les formulaires et requêtes d'écriture.
- Les actions métier qui modifient les données passent par POST : présence, lecture de messages, lecture de notifications, exports et actions de modération. Les opérations de lecture en GET ne marquent plus les éléments comme lus. Le callback OAuth Google reste le retour de redirection standard du fournisseur.
- Limitation de débit persistante en base pour l'inscription, les messages, les likes, les commentaires, les stories et les heartbeats ; la protection de connexion repose également sur les tentatives enregistrées en base.
- Validation d'image par Pillow sur le contenu réel : JPG/PNG uniquement, 2 Mo maximum par image, noms aléatoires, redimensionnement/réencodage ; SVG et fichiers déguisés refusés. La taille cumulée des images d'une publication est contrôlée.
- Vérification des droits au niveau objet pour les publications, commentaires, conversations et téléchargements. Le téléchargement est refusé côté serveur lorsque l'auteur ne l'autorise pas.
- Exports CSV réservés à l'admin, sans mot de passe ni haché, journalisés et avec neutralisation des cellules pouvant déclencher une formule.
- Journal d'audit des opérations d'administration sensibles, pages d'erreur personnalisées et en-têtes de sécurité.
- Configuration de production exigeant une clé secrète, un domaine autorisé, un chemin admin privé et une URL PostgreSQL.

### Fonctionnalités client et interface

- Profil : édition, avatar, biographie et descriptions, présence, compteurs, onglets Publications/Photos/Stories, listes abonnés/abonnements.
- Publications : création, modification, suppression par l'auteur, fil paginé, onglets Tous/Abonnements, images, règles de téléchargement et compteurs.
- Likes : unicité en base, bouton pouce permanent, cœur rouge collectif à partir de dix likes et mise à jour AJAX avec secours HTML.
- Commentaires : réponses imbriquées, chargement progressif, insertion AJAX, suppression logique lorsque des réponses existent, compteur global et limite de 500 commentaires par publication.
- Abonnements : suivre/ne plus suivre, refus de l'auto-abonnement, listes, fil personnalisé et notifications aux abonnés lors d'une nouvelle publication.
- Stories : images validées, expiration à 24 heures, barre de stories, distinction non vue/vue et enregistrement des vues par POST.
- Notifications : centre paginé, compteur, regroupement des likes, lecture explicite par POST, action Tout marquer comme lu et rafraîchissement périodique.
- Messagerie : conversation privée créée depuis un profil, historique paginé, messages de 1 000 caractères, compteur non lu par conversation, polling et présence en ligne/dernière activité.
- Signalements sur publications, commentaires et profils, avec motifs fermés, précision limitée, unicité et traitement par l'administration.
- Thème clair par défaut et thème sombre persistant sur les pages client, d'authentification, admin et d'erreur.
- Icônes d'interface Font Awesome (`fas`/`far`) et SVG ; aucun emoji utilisé comme icône.

## 3. Vérifications effectuées

Dernière exécution sur l'environnement de travail fourni dans l'archive :

| Vérification | Résultat |
|---|---:|
| `makemigrations --check --dry-run` | Aucune migration manquante |
| `manage.py test ChatBrigi` | **44 tests réussis** |
| `manage.py check` | Aucune anomalie |
| `manage.py check --deploy` | Aucune alerte avec un réglage de contrôle de production et une base SQLite de substitution |
| Compilation des gabarits Django | 35 gabarits, 0 erreur |
| Syntaxe JavaScript (`node --check`) | 0 erreur sur les scripts testés |
| Formulaires POST sans CSRF | 0 trouvé |
| Emoji dans HTML/CSS/JS | 0 trouvé |
| Parcours HTTP de fumée | accueil, authentification, fil, profils, relations, notifications, messagerie, pages admin : réponses attendues |
| Chemin `/admin/` | 404 |

**Limite de vérification :** l'environnement virtuel inclus dans l'archive d'origine utilisait Django 6.1.4 et ne contenait pas le pilote PostgreSQL. La livraison épingle Django 5.2.15 (branche LTS) et `psycopg[binary]` dans `requirements.txt`. Les tests et contrôles ci-dessus ont été exécutés avec les bibliothèques disponibles dans l'environnement fourni ; la connexion réelle à une instance PostgreSQL et le contrôle final après installation des dépendances épinglées doivent être effectués dans l'environnement de déploiement.

## 4. Pondération du cahier des charges

Le barème de la page 16 répartit la note ainsi : sécurité MVP 30 %, fonctionnel client MVP 30 %, administration MVP 15 %, interface MVP 10 %, qualité/documentation 10 %, puis jusqu'à 5 % de bonus. La page 17 précise qu'un MVP incomplet ne peut pas être compensé par les bonus et qu'un échec à un test de sécurité de la section 4.3 entraîne une pénalité de 10 points. La recette manuelle de sécurité reste donc prioritaire.

## 5. Éléments encore à terminer ou à valider

### Écarts de structure et MVP

- Le code métier reste dans une seule application Django `ChatBrigi`. Le cahier des charges (page 4) recommande des applications séparées `comptes`, `social`, `messagerie`, `notifications`, `administration` et `noyau`. Une refactorisation en plusieurs applications reste à faire.
- Le workflow de republication n'est pas livré. Le compteur de republications demandé avec les compteurs de publication (CLI-PUB-07) reste donc incomplet ; la republication elle-même est classée Bonus dans le cahier des charges.
- Le contrôle visuel et fonctionnel complet de chaque critère MVP doit encore être réalisé avec le protocole de recette, notamment les cas limites sur les commentaires profondément imbriqués, les téléchargements et les droits admin.

### Bonus non livrés

- TOTP pour l'administration.
- WebSocket/Django Channels pour la messagerie et les notifications (le MVP utilise le polling AJAX).
- Visionneuse story avec défilement automatique, liste des vues et historique des stories.
- Photo de couverture et gestion complète d'une galerie indépendante.
- Republication complète et republication d'image seule.
- Suppression d'une conversation pour soi.
- Graphiques d'administration et utilisateur le plus aimé du mois.

### Recette et livrables académiques

- Le seuil de performance « moins de 2 secondes pour 50 utilisateurs simulés » n'a pas été mesuré par un test de charge.
- La compatibilité Chrome/Firefox/Edge et l'affichage à 360 px doivent être vérifiés sur de vrais navigateurs/appareils.
- Le contraste WCAG 4,5:1 n'a pas fait l'objet d'un audit automatisé ; les couleurs et états ont été harmonisés, mais la mesure reste à effectuer.
- L'archive fournie ne contient pas de dépôt `.git` exploitable : l'historique des commits ne peut donc pas être vérifié.
- Le jeu de données de démonstration, les captures du rapport de tests de sécurité et le support de soutenance restent à produire.
- Avant de remplacer le dossier local, sauvegarder les données de `db.sqlite3` et le contenu de `media/` s'ils existent. Ils ne sont volontairement pas inclus dans l'archive corrigée.

## 6. Priorité conseillée avant la soutenance

1. Installer les dépendances épinglées dans un environnement virtuel propre et relancer les 43 tests.
2. Appliquer les migrations sur une copie de la base de données existante, puis vérifier les données et médias.
3. Faire la recette manuelle de tous les critères MVP de sécurité et d'administration.
4. Mesurer le responsive, les contrastes et la performance.
5. Finaliser le découpage en applications Django et produire les livrables académiques restants.

Le cahier des charges (page 17) précise qu'un code généré avec une assistance IA doit être compris et maîtrisé par l'étudiant, car un contrôle oral peut porter sur les choix techniques et les extraits de code. Il faut donc relire, tester et être capable d'expliquer chaque correction avant la soutenance.
