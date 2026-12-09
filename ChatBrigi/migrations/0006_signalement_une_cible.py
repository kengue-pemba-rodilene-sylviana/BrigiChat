from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("ChatBrigi", "0005_ratelimitevent")]
    operations = [
        migrations.AddConstraint(
            model_name="signalement",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(publication__isnull=False, commentaire__isnull=True, profil__isnull=True)
                    | models.Q(publication__isnull=True, commentaire__isnull=False, profil__isnull=True)
                    | models.Q(publication__isnull=True, commentaire__isnull=True, profil__isnull=False)
                ),
                name="signalement_une_cible",
            ),
        ),
    ]
