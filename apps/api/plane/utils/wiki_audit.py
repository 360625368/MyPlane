# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from plane.db.models import WikiAuditEvent


def record_wiki_audit(node, actor_id, action):
    WikiAuditEvent.objects.create(
        workspace_id=node.workspace_id, node_id=node.id, node_name=node.name, actor_id=actor_id, action=action
    )
