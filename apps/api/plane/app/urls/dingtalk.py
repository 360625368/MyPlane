# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only

from django.urls import path
from plane.app.views.workspace.dingtalk import DingTalkSettingsEndpoint, DingTalkMessageEndpoint

urlpatterns = [
    path("workspaces/<str:slug>/dingtalk/", DingTalkSettingsEndpoint.as_view(), name="dingtalk-settings"),
    path("workspaces/<str:slug>/dingtalk/messages/", DingTalkMessageEndpoint.as_view(), name="dingtalk-messages"),
]
