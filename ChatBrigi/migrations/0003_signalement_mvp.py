from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("ChatBrigi", "0002_reel_commentairereel_likereel")]
    operations = [
        migrations.AddField(
            model_name="signalement", name="profil",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="signalements_profil", to="ChatBrigi.utilisateur"),
        ),
        migrations.AddField(
            model_name="signalement", name="precision",
            field=models.CharField(blank=True, max_length=500),
        ),
        migrations.AddField(
            model_name="signalement", name="traite_par",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="signalements_traites", to="ChatBrigi.utilisateur"),
        ),
        migrations.AddField(
            model_name="signalement", name="note_traitement",
            field=models.CharField(blank=True, max_length=500),
        ),
        migrations.AddField(
            model_name="signalement", name="date_traitement",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="signalement", name="motif",
            field=models.CharField(choices=[("spam", "Spam"), ("harcelement", "Harcèlement"), ("contenu_illicite", "Contenu illicite"), ("autre", "Autre")], max_length=30),
        ),
        migrations.AlterField(
            model_name="signalement", name="statut",
            field=models.CharField(choices=[("en_attente", "Non traité"), ("traite", "Traité"), ("rejete", "Rejeté")], default="en_attente", max_length=20),
        ),
        migrations.AddConstraint(
            model_name="signalement",
            constraint=models.UniqueConstraint(fields=("signaleur", "publication"), name="uniq_signalement_publication"),
        ),
        migrations.AddConstraint(
            model_name="signalement",
            constraint=models.UniqueConstraint(fields=("signaleur", "commentaire"), name="uniq_signalement_commentaire"),
        ),
        migrations.AddConstraint(
            model_name="signalement",
            constraint=models.UniqueConstraint(fields=("signaleur", "profil"), name="uniq_signalement_profil"),
        ),
    ]
