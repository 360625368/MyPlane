# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Effective Wiki access for one member on one node.

The chain is ordered from the workspace root to the node itself. Each entry
carries the explicit grant for that member, if one exists. The root is editable
for every non-guest workspace member, but that access is not inherited. A node
without an explicit grant stays invisible unless a nearer ancestor has one.
A creator can edit their own node and the descendants of their folders. For
other members, an explicit child grant overrides inherited access, including an
invisible parent. Navigation-only ancestors do not change inherited access.
"""

INVISIBLE = "invisible"
VISIBLE = "visible"
EDITABLE = "editable"

ACCESS_LEVELS = (INVISIBLE, VISIBLE, EDITABLE)


def _is_creator(node):
    return node["owned_by_id"] is not None and str(node["owned_by_id"]) == str(node["user_id"])


def resolve_access(chain):
    """Resolve the nearest explicit grant, with creator access taking precedence."""
    current = INVISIBLE
    inherited = None
    creator = False
    for node in chain:
        if node["is_root"]:
            current = EDITABLE
            inherited = None
            continue
        explicit = node.get("explicit")
        if explicit is not None:
            inherited = explicit
        creator = creator or _is_creator(node)
        current = EDITABLE if creator else (inherited or INVISIBLE)
    return current


def navigation_ancestor_ids(nodes_by_id, access_by_id):
    """Folders needed to reach accessible descendants, without granting inherited access."""
    ancestors = set()
    for node_id, access in access_by_id.items():
        if not can_view(access):
            continue
        node = nodes_by_id[node_id]
        parent = nodes_by_id.get(node.parent_id)
        while parent is not None and parent.id not in ancestors:
            ancestors.add(parent.id)
            parent = nodes_by_id.get(parent.parent_id)
    return ancestors


def can_view(access):
    return access in (VISIBLE, EDITABLE)


def can_create_child(access):
    return access == EDITABLE


def has_ancestor_creator(node, user_id, nodes_by_id):
    parent = nodes_by_id.get(node.parent_id)
    while parent is not None:
        if not parent.is_root and parent.node_type == "folder" and parent.owned_by_id == user_id:
            return True
        parent = nodes_by_id.get(parent.parent_id)
    return False


def is_wiki_owner(workspace_id, user_id):
    from plane.db.models import Workspace

    return Workspace.objects.filter(id=workspace_id, owner_id=user_id).exists()
