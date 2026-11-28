from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("db", "0131_dingtalk_integration")]
    operations = [
        migrations.AddField(model_name="dingtalkintegration", name=name, field=models.BooleanField(default=False))
        for name in ("notify_created", "notify_updated", "notify_deleted")
    ]
