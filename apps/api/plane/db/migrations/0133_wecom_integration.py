from django.db import migrations, models
import django.db.models.deletion


def reset_provider(apps, schema_editor):
    Integration = apps.get_model("db", "WeComIntegration")
    Binding = apps.get_model("db", "WeComMemberBinding")
    Binding.objects.all().delete()
    Integration.objects.all().update(enabled=False, corp_id="", agent_id="", secret_encrypted="")


class Migration(migrations.Migration):
    dependencies = [("db", "0132_dingtalk_work_item_notifications")]
    operations = [
        migrations.RenameModel("DingTalkIntegration", "WeComIntegration"),
        migrations.RenameModel("DingTalkMemberBinding", "WeComMemberBinding"),
        migrations.RemoveConstraint("wecommemberbinding", "dingtalk_one_binding_per_member"),
        migrations.RemoveConstraint("wecommemberbinding", "dingtalk_unique_user_binding"),
        migrations.RenameField("wecomintegration", "robot_code", "agent_id"),
        migrations.RenameField("wecommemberbinding", "dingtalk_user_id", "wecom_user_id"),
        migrations.RemoveField("wecomintegration", "app_key"),
        migrations.AlterField(
            "wecomintegration",
            "workspace",
            models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="wecom", to="db.workspace"),
        ),
        migrations.AddConstraint(
            "wecommemberbinding",
            models.UniqueConstraint(fields=["integration", "member"], name="wecom_one_binding_per_member"),
        ),
        migrations.AddConstraint(
            "wecommemberbinding",
            models.UniqueConstraint(fields=["integration", "wecom_user_id"], name="wecom_unique_user_binding"),
        ),
        migrations.RunPython(reset_provider, migrations.RunPython.noop),
    ]
