# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json

from django.core.management.base import BaseCommand, CommandError

from plane.db.models import WikiNode, WikiNodePermission, Workspace


class Command(BaseCommand):
    help = "List existing invisible Wiki grants for an ancestor folder's creator."

    def add_arguments(self, parser):
        parser.add_argument("workspace_slug")

    def handle(self, *args, **options):
        workspace = Workspace.objects.filter(slug=options["workspace_slug"]).first()
        if workspace is None:
            raise CommandError("Workspace not found")
        nodes = {
            node["id"]: node
            for node in WikiNode.objects.filter(workspace=workspace).values(
                "id", "parent_id", "name", "node_type", "is_root", "owned_by_id"
            )
        }
        grants = WikiNodePermission.objects.filter(workspace=workspace, access=WikiNodePermission.INVISIBLE).order_by(
            "node_id", "id"
        )
        findings = []
        for grant in grants:
            node = nodes.get(grant.node_id)
            if node is None:
                continue
            parent = nodes.get(node["parent_id"])
            while parent is not None and not parent["is_root"]:
                if parent["node_type"] == WikiNode.FOLDER and parent["owned_by_id"] == grant.member_id:
                    findings.append(
                        {
                            "grant_id": grant.id,
                            "node_id": grant.node_id,
                            "node_name": node["name"],
                            "member_id": grant.member_id,
                            "ancestor_id": parent["id"],
                            "ancestor_name": parent["name"],
                        }
                    )
                parent = nodes.get(parent["parent_id"])

        self.stdout.write(json.dumps(findings, default=str, ensure_ascii=False, indent=2))
