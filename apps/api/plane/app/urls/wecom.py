# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only

from django.urls import path
from plane.app.views.workspace.wecom import WeComSettingsEndpoint, WeComMessageEndpoint

urlpatterns = [
    path("workspaces/<str:slug>/wecom/", WeComSettingsEndpoint.as_view(), name="wecom-settings"),
    path("workspaces/<str:slug>/wecom/messages/", WeComMessageEndpoint.as_view(), name="wecom-messages"),
]
