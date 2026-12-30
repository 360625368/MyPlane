from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("db", "0136_issue_acceptance_criteria")]
    operations = [
        migrations.AddField(
            model_name="wecomintegration", name="notify_comment", field=models.BooleanField(default=False)
        )
    ]
