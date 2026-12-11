# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from plane.app.views.wiki.changes import WikiChangeRequestDetailEndpoint, WikiChangeRequestEndpoint
from plane.app.views.wiki.base import (
    WikiNodeAccessEndpoint,
    WikiNodeEndpoint,
    WikiNodePermanentDeleteEndpoint,
    WikiNodeRestoreEndpoint,
    WikiTrashEndpoint,
)
from plane.app.views.wiki.comments import WikiCommentsEndpoint
from plane.app.views.wiki.document import (
    WikiNodeDescriptionEndpoint,
    WikiNodeDuplicateEndpoint,
    WikiNodeStateEndpoint,
    WikiNodeVersionEndpoint,
    WikiRecentEndpoint,
    WikiSearchEndpoint,
)

from plane.app.views.wiki.audit import WikiAuditEndpoint

urlpatterns = [
    path("workspaces/<str:slug>/wiki/audit/", WikiAuditEndpoint.as_view()),
    path(
        "workspaces/<str:slug>/wiki/nodes/<uuid:node_id>/comments/",
        WikiCommentsEndpoint.as_view(http_method_names=["get", "post", "head", "options"]),
        name="wiki-comments",
    ),
    path(
        "workspaces/<str:slug>/wiki/nodes/<uuid:node_id>/comments/<uuid:comment_id>/",
        WikiCommentsEndpoint.as_view(http_method_names=["patch", "delete", "options"]),
        name="wiki-comment",
    ),
    path("workspaces/<str:slug>/wiki/nodes/", WikiNodeEndpoint.as_view(), name="wiki-nodes"),
    path("workspaces/<str:slug>/wiki/nodes/<uuid:node_id>/", WikiNodeEndpoint.as_view(), name="wiki-node"),
    path(
        "workspaces/<str:slug>/wiki/nodes/<uuid:node_id>/restore/",
        WikiNodeRestoreEndpoint.as_view(),
        name="wiki-node-restore",
    ),
    path(
        "workspaces/<str:slug>/wiki/trash/<uuid:node_id>/",
        WikiNodePermanentDeleteEndpoint.as_view(),
        name="wiki-node-permanent-delete",
    ),
    path("workspaces/<str:slug>/wiki/trash/", WikiTrashEndpoint.as_view(), name="wiki-trash"),
    path("workspaces/<str:slug>/wiki/search/", WikiSearchEndpoint.as_view(), name="wiki-search"),
    path("workspaces/<str:slug>/wiki/recent/", WikiRecentEndpoint.as_view(), name="wiki-recent"),
    path(
        "workspaces/<str:slug>/wiki/nodes/<uuid:node_id>/description/",
        WikiNodeDescriptionEndpoint.as_view(),
        name="wiki-node-description",
    ),
    path(
        "workspaces/<str:slug>/wiki/nodes/<uuid:node_id>/versions/",
        WikiNodeVersionEndpoint.as_view(),
        name="wiki-node-versions",
    ),
    path(
        "workspaces/<str:slug>/wiki/nodes/<uuid:node_id>/state/",
        WikiNodeStateEndpoint.as_view(),
        name="wiki-node-state",
    ),
    path(
        "workspaces/<str:slug>/wiki/nodes/<uuid:node_id>/duplicate/",
        WikiNodeDuplicateEndpoint.as_view(),
        name="wiki-node-duplicate",
    ),
    path(
        "workspaces/<str:slug>/wiki/nodes/<uuid:node_id>/changes/",
        WikiChangeRequestEndpoint.as_view(),
        name="wiki-node-changes",
    ),
    path(
        "workspaces/<str:slug>/wiki/nodes/<uuid:node_id>/changes/<uuid:change_id>/",
        WikiChangeRequestDetailEndpoint.as_view(),
        name="wiki-node-change",
    ),
    path(
        "workspaces/<str:slug>/wiki/nodes/<uuid:node_id>/access/",
        WikiNodeAccessEndpoint.as_view(),
        name="wiki-node-access",
    ),
]
