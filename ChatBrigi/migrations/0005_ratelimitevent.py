from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("ChatBrigi", "0004_publication_est_supprimee")]
    operations = [
        migrations.CreateModel(
            name="RateLimitEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.CharField(db_index=True, max_length=255)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
            ],
            options={"db_table": "noyau_rate_limit_event"},
        ),
        migrations.AddIndex(
            model_name="ratelimitevent",
            index=models.Index(fields=["key", "created_at"], name="rate_key_created_idx"),
        ),
    ]
