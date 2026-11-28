# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only

from django.db import IntegrityError, transaction
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from plane.app.permissions import ROLE, allow_permission
from plane.app.views.base import BaseAPIView
from plane.db.models import DingTalkIntegration, DingTalkMemberBinding, Workspace, WorkspaceMember
from plane.license.utils.encryption import encrypt_data
from plane.utils.dingtalk import DingTalkError, access_token, send_member_message


class ConfigSerializer(serializers.Serializer):
    corp_id = serializers.CharField(max_length=255)
    app_key = serializers.CharField(max_length=255)
    app_secret = serializers.CharField(max_length=2048, required=False, allow_blank=True, write_only=True)
    robot_code = serializers.CharField(max_length=255)
    enabled = serializers.BooleanField()
    notify_created = serializers.BooleanField(required=False)
    notify_updated = serializers.BooleanField(required=False)
    notify_deleted = serializers.BooleanField(required=False)


class BindingSerializer(serializers.Serializer):
    member_id = serializers.UUIDField()
    dingtalk_user_id = serializers.CharField(max_length=255, allow_blank=True)


class MessageSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=["check", "send"])
    member_id = serializers.UUIDField(required=False)
    content = serializers.CharField(max_length=2000, required=False)


class DingTalkThrottle(UserRateThrottle):
    scope = "dingtalk"
    rate = "10/minute"


def _config_data(config):
    if config is None:
        return {
            "corp_id": "",
            "app_key": "",
            "robot_code": "",
            "enabled": False,
            "has_secret": False,
            "notify_created": False,
            "notify_updated": False,
            "notify_deleted": False,
        }
    return {
        "corp_id": config.corp_id,
        "app_key": config.app_key,
        "robot_code": config.robot_code,
        "enabled": config.enabled,
        "notify_created": config.notify_created,
        "notify_updated": config.notify_updated,
        "notify_deleted": config.notify_deleted,
        "has_secret": bool(config.secret_encrypted),
    }


def _members(workspace):
    return WorkspaceMember.objects.filter(
        workspace=workspace,
        is_active=True,
        member__is_bot=False,
        member__is_active=True,
    ).select_related("member")


class DingTalkSettingsEndpoint(BaseAPIView):
    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def get(self, request, slug):
        workspace = Workspace.objects.get(slug=slug)
        config = DingTalkIntegration.objects.filter(workspace=workspace).first()
        bindings = {
            row.member_id: row.dingtalk_user_id for row in DingTalkMemberBinding.objects.filter(integration=config)
        }
        return Response(
            {
                "config": _config_data(config),
                "members": [
                    {
                        "id": str(row.member_id),
                        "name": row.member.display_name or row.member.email,
                        "avatar_url": row.member.avatar_url,
                        "dingtalk_user_id": bindings.get(row.member_id, ""),
                    }
                    for row in _members(workspace)
                ],
            }
        )

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    @transaction.atomic
    def put(self, request, slug):
        payload = ConfigSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        workspace = Workspace.objects.select_for_update().get(slug=slug)
        config = DingTalkIntegration.objects.filter(workspace=workspace).first()
        secret = data.pop("app_secret", "")
        if config is None:
            if not secret:
                return Response({"error": "dingtalk_secret_required"}, status=400)
            config = DingTalkIntegration(workspace=workspace)
        elif config.app_key != data["app_key"] and not secret:
            return Response({"error": "dingtalk_secret_required"}, status=400)
        if secret:
            encrypted = encrypt_data(secret)
            if not encrypted:
                return Response({"error": "dingtalk_secret_unavailable"}, status=503)
            config.secret_encrypted = encrypted
        for field, value in data.items():
            setattr(config, field, value)
        config.save()
        return Response(_config_data(config))

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def patch(self, request, slug):
        payload = BindingSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        workspace = Workspace.objects.get(slug=slug)
        try:
            with transaction.atomic():
                config = DingTalkIntegration.objects.select_for_update().filter(workspace=workspace).first()
                if config is None:
                    return Response({"error": "dingtalk_not_configured"}, status=400)
                member_id = payload.validated_data["member_id"]
                if not _members(workspace).filter(member_id=member_id).exists():
                    return Response({"error": "invalid_member"}, status=400)
                user_id = payload.validated_data["dingtalk_user_id"]
                if user_id:
                    DingTalkMemberBinding.objects.update_or_create(
                        integration=config, member_id=member_id, defaults={"dingtalk_user_id": user_id}
                    )
                else:
                    DingTalkMemberBinding.objects.filter(integration=config, member_id=member_id).delete(soft=False)
        except IntegrityError:
            return Response({"error": "dingtalk_user_already_bound"}, status=400)
        return Response(status=status.HTTP_204_NO_CONTENT)


class DingTalkMessageEndpoint(BaseAPIView):
    throttle_classes = [DingTalkThrottle]

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def post(self, request, slug):
        payload = MessageSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        workspace = Workspace.objects.get(slug=slug)
        config = DingTalkIntegration.objects.filter(workspace=workspace).first()
        if config is None:
            return Response({"error": "dingtalk_not_configured"}, status=400)
        try:
            if data["action"] == "check":
                access_token(config, refresh=True)
                return Response({"success": True})
            if not data.get("member_id") or not data.get("content"):
                return Response({"error": "dingtalk_message_required"}, status=400)
            if not _members(workspace).filter(member_id=data["member_id"]).exists():
                return Response({"error": "invalid_member"}, status=400)
            binding = DingTalkMemberBinding.objects.filter(integration=config, member_id=data["member_id"]).first()
            if binding is None:
                return Response({"error": "dingtalk_member_unbound"}, status=400)
            query_key = send_member_message(config, binding, data["content"])
            return Response({"success": True, "process_query_key": query_key})
        except DingTalkError as exc:
            code = str(exc)
            response_status = 429 if code == "dingtalk_rate_limited" else status.HTTP_400_BAD_REQUEST
            return Response({"error": code}, status=response_status)
