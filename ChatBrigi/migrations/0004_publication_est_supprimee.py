from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("ChatBrigi", "0003_signalement_mvp")]
    operations = [
        migrations.AddField(
            model_name="publication", name="est_supprimee",
            field=models.BooleanField(default=False),
        ),
    ]
