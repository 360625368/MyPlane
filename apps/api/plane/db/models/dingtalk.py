# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only

from django.conf import settings
from django.db import models

from .base import BaseModel


class DingTalkIntegration(BaseModel):
    workspace = models.OneToOneField("db.Workspace", on_delete=models.CASCADE, related_name="dingtalk")
    corp_id = models.CharField(max_length=255)
    app_key = models.CharField(max_length=255)
    secret_encrypted = models.TextField()
    robot_code = models.CharField(max_length=255)
    enabled = models.BooleanField(default=False)
    notify_created = models.BooleanField(default=False)
    notify_updated = models.BooleanField(default=False)
    notify_deleted = models.BooleanField(default=False)


class DingTalkMemberBinding(BaseModel):
    integration = models.ForeignKey(DingTalkIntegration, on_delete=models.CASCADE, related_name="bindings")
    member = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    dingtalk_user_id = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["integration", "member"], name="dingtalk_one_binding_per_member"),
            models.UniqueConstraint(fields=["integration", "dingtalk_user_id"], name="dingtalk_unique_user_binding"),
        ]
