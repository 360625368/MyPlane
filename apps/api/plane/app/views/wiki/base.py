# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from plane.app.views.base import BaseAPIView
from plane.db.models import User, WikiChangeRequest, WikiNode, WikiNodePermission, Workspace, WorkspaceMember
from plane.utils.wiki_audit import record_wiki_audit
from plane.utils.wiki_access import (
    has_ancestor_creator,
    EDITABLE,
    INVISIBLE,
    VISIBLE,
    can_create_child,
    can_view,
    resolve_access,
    navigation_ancestor_ids,
)

ADMIN_ROLE = 20
MEMBER_ROLE = 15


class WikiMemberPermission(BasePermission):
    """Workspace admins and members can use Wiki. Guests cannot."""

    def has_permission(self, request, view):
        if request.user.is_anonymous:
            return False
        return WorkspaceMember.objects.filter(
            member=request.user,
            workspace__slug=view.workspace_slug,
            role__in=[ADMIN_ROLE, MEMBER_ROLE],
            is_active=True,
        ).exists()


def _not_found():
    return Response({"error": "not_found"}, status=status.HTTP_404_NOT_FOUND)


def _workspace_or_404(slug):
    workspace = Workspace.objects.filter(slug=slug).first()
    if workspace is None:
        return None, _not_found()
    return workspace, None


def ensure_wiki_root(workspace):
    root = WikiNode.objects.filter(workspace=workspace, is_root=True).first()
    if root is not None:
        return root
    try:
        with transaction.atomic():
            return WikiNode.objects.create(
                workspace=workspace,
                name="Wiki",
                node_type=WikiNode.FOLDER,
                is_root=True,
                owned_by=None,
                parent=None,
            )
    except IntegrityError:
        return WikiNode.objects.get(workspace=workspace, is_root=True)


def _explicit_map(workspace):
    grants = {}
    for permission in WikiNodePermission.objects.filter(workspace=workspace).values("node_id", "member_id", "access"):
        grants[(permission["node_id"], permission["member_id"])] = permission["access"]
    return grants


def _chain(node, nodes_by_id, explicit, user_id):
    lineage = []
    current = node
    while current is not None:
        lineage.append(current)
        current = nodes_by_id.get(current.parent_id) if current.parent_id else None
    lineage.reverse()
    return [
        {
            "is_root": item.is_root,
            "owned_by_id": item.owned_by_id,
            "user_id": user_id,
            "explicit": explicit.get((item.id, user_id)),
        }
        for item in lineage
    ]


def effective_access(node, user_id, nodes_by_id, explicit):
    if node.workspace.owner_id == user_id:
        return EDITABLE
    access = resolve_access(_chain(node, nodes_by_id, explicit, user_id))
    return VISIBLE if access == INVISIBLE and str(user_id) in node.critical_signers else access


def _load_nodes(workspace):
    nodes = list(WikiNode.objects.filter(workspace=workspace).select_related("workspace"))
    return {node.id: node for node in nodes}


def _is_creator(node, user):
    return node.owned_by_id == user.id or node.workspace.owner_id == user.id


def _can_publish_or_delete(node, user, nodes_by_id=None):
    return _is_creator(node, user) or has_ancestor_creator(
        node, user.id, nodes_by_id if nodes_by_id is not None else _load_nodes(node.workspace)
    )


def _can_review(node, user, nodes_by_id=None):
    return str(user.id) in node.critical_signers or _can_publish_or_delete(node, user, nodes_by_id)


def _trash_nodes(nodes, user_id, *, actor_id=None):
    for node in nodes:
        record_wiki_audit(node, actor_id or user_id, "delete")
    deleted_at = timezone.now()
    WikiNode.objects.filter(id__in=[node.id for node in nodes]).update(
        deleted_at=deleted_at, deleted_by_id=user_id, updated_at=deleted_at
    )


def _trash_queryset(workspace, user):
    nodes = WikiNode.all_objects.filter(workspace=workspace, is_root=False, deleted_at__isnull=False)
    if workspace.owner_id != user.id:
        nodes = nodes.filter(Q(deleted_by=user) | Q(deleted_by__isnull=True, owned_by=user))
    return nodes


def _can_target_root(node, user):
    return not node.is_root or node.workspace.owner_id == user.id


def _serialize_node(node, user, access, nodes_by_id=None):
    navigation_only = not can_view(access)
    creator = not navigation_only and _is_creator(node, user)
    publisher = not navigation_only and _can_publish_or_delete(node, user, nodes_by_id)
    active_file = node.node_type == WikiNode.FILE and not node.is_locked and not node.archived_at
    critical = bool(node.critical_signers)
    manage = creator and not node.is_root and (not critical or node.workspace.owner_id == user.id)
    return {
        "id": str(node.id),
        "parent_id": str(node.parent_id) if node.parent_id else None,
        "name": node.name,
        "node_type": node.node_type,
        "is_root": node.is_root,
        "sort_order": node.sort_order,
        "owned_by": str(node.owned_by_id) if node.owned_by_id and not navigation_only else None,
        "access": VISIBLE if navigation_only else access,
        "navigation_only": navigation_only,
        "is_creator": creator,
        "can_delete": publisher and not node.is_root,
        "can_manage_access": manage,
        "can_archive": manage,
        "can_rename": manage,
        "can_move": manage,
        "can_create_child": (
            node.node_type == WikiNode.FOLDER
            and can_create_child(access)
            and not node.archived_at
            and _can_target_root(node, user)
        ),
        "is_locked": False if navigation_only else node.is_locked,
        "archived_at": None if navigation_only else node.archived_at,
        "logo_props": {} if navigation_only else node.logo_props,
        "color": "" if navigation_only else node.color,
        "view_props": {} if navigation_only else node.view_props,
        "can_edit_body": publisher and active_file and not critical,
        "can_start_change": active_file and access == EDITABLE and (critical or not publisher),
        "can_review": node.node_type == WikiNode.FILE
        and not navigation_only
        and (publisher or str(user.id) in node.critical_signers),
        "workspace_owner": str(node.workspace.owner_id)
        if not navigation_only and node.workspace.owner_id == user.id
        else None,
        "can_transfer": not node.is_root and node.workspace.owner_id == user.id,
        "can_configure_critical": node.node_type == WikiNode.FILE and node.workspace.owner_id == user.id,
        "is_critical": critical and not navigation_only,
        "critical_signers": node.critical_signers if node.workspace.owner_id == user.id else [],
    }


def _as_uuid(value):
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _visible_node(workspace, user, node_id, *, include_navigation=False):
    node_id = _as_uuid(node_id)
    nodes_by_id = _load_nodes(workspace)
    node = nodes_by_id.get(node_id) if node_id else None
    if node is None:
        return None, None, None, None
    explicit = _explicit_map(workspace)
    access = effective_access(node, user.id, nodes_by_id, explicit)
    if not can_view(access):
        if not include_navigation or node.node_type != WikiNode.FOLDER:
            return None, None, None, None
        accesses = {item.id: effective_access(item, user.id, nodes_by_id, explicit) for item in nodes_by_id.values()}
        # Navigation visibility must never become an inherited grant.
        if node.id not in navigation_ancestor_ids(nodes_by_id, accesses):
            return None, None, None, None
    return node, access, nodes_by_id, explicit


def _descendant_ids(node_id, nodes_by_id):
    children = {}
    for node in nodes_by_id.values():
        children.setdefault(node.parent_id, []).append(node.id)
    pending = list(children.get(node_id, []))
    found = []
    while pending:
        current = pending.pop()
        found.append(current)
        pending.extend(children.get(current, []))
    return found


def _archived_branch_ids(nodes_by_id):
    hidden = {node.id for node in nodes_by_id.values() if node.archived_at}
    changed = True
    while changed:
        changed = False
        for node in nodes_by_id.values():
            if node.parent_id in hidden and node.id not in hidden:
                hidden.add(node.id)
                changed = True
    return hidden


def _remember_visit(workspace, user, node, entity_name="wiki"):
    from plane.db.models import UserRecentVisit

    visit = UserRecentVisit.objects.filter(
        workspace=workspace,
        user=user,
        entity_name=entity_name,
        entity_identifier=node.id,
    ).first()
    if visit is None:
        UserRecentVisit.objects.create(
            workspace=workspace,
            user=user,
            entity_name=entity_name,
            entity_identifier=node.id,
        )
        return
    from django.utils import timezone

    visit.visited_at = timezone.now()
    visit.save(update_fields=["visited_at", "updated_at"])


def _eligible_member(workspace, member_id):
    return WorkspaceMember.objects.filter(
        workspace=workspace,
        member_id=member_id,
        role__in=[ADMIN_ROLE, MEMBER_ROLE],
        is_active=True,
    ).exists()


class WikiNodeEndpoint(BaseAPIView):
    permission_classes = [WikiMemberPermission]

    def get(self, request, slug, node_id=None):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        ensure_wiki_root(workspace)
        if node_id is None:
            nodes_by_id = _load_nodes(workspace)
            explicit = _explicit_map(workspace)
            archived_only = request.query_params.get("archived") == "1"
            hidden = _archived_branch_ids(nodes_by_id)
            eligible = {
                node.id: node
                for node in nodes_by_id.values()
                if (node.archived_at is not None if archived_only else node.id not in hidden)
            }
            accesses = {
                node.id: effective_access(node, request.user.id, nodes_by_id, explicit) for node in eligible.values()
            }
            ancestors = navigation_ancestor_ids(nodes_by_id, accesses)
            visible = []
            for node in nodes_by_id.values():
                access = accesses.get(node.id, INVISIBLE)
                if not can_view(access):
                    if node.node_type != WikiNode.FOLDER or node.id not in ancestors:
                        continue
                if archived_only:
                    if node.archived_at is None:
                        continue
                elif node.id in hidden:
                    continue
                visible.append(_serialize_node(node, request.user, access, nodes_by_id))
            visible.sort(key=lambda item: (item["sort_order"], item["name"]))
            return Response(visible, status=status.HTTP_200_OK)

        node, access, nodes_by_id, explicit = _visible_node(workspace, request.user, node_id, include_navigation=True)
        if node is None:
            return _not_found()
        if node.node_type == WikiNode.FILE:
            _remember_visit(workspace, request.user, node)
        payload = _serialize_node(node, request.user, access, nodes_by_id)
        parent = nodes_by_id.get(node.parent_id)
        payload["can_duplicate"] = (
            node.node_type == WikiNode.FILE
            and parent is not None
            and not parent.archived_at
            and _can_target_root(parent, request.user)
            and can_create_child(effective_access(parent, request.user.id, nodes_by_id, explicit))
        )
        if can_view(access):
            payload["base_version"] = node.updated_at.isoformat()
            payload["description_html"] = node.description_html
            payload["description_json"] = node.description_json
        return Response(payload, status=status.HTTP_200_OK)

    @transaction.atomic
    def post(self, request, slug):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        workspace = Workspace.objects.select_for_update().get(id=workspace.id)
        ensure_wiki_root(workspace)
        parent_id = request.data.get("parent_id")
        name = (request.data.get("name") or "").strip()
        node_type = request.data.get("node_type")
        if node_type not in (WikiNode.FOLDER, WikiNode.FILE) or not name or len(name) > 255 or not parent_id:
            return Response({"error": "invalid"}, status=status.HTTP_400_BAD_REQUEST)

        parent, parent_access, _, _ = _visible_node(workspace, request.user, parent_id)
        if parent is None:
            return _not_found()
        if not _can_target_root(parent, request.user):
            return Response({"error": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
        if parent.node_type != WikiNode.FOLDER or not can_create_child(parent_access):
            return Response({"error": "invalid_parent"}, status=status.HTTP_400_BAD_REQUEST)

        node = WikiNode.objects.create(
            workspace=workspace,
            parent=parent,
            name=name,
            node_type=node_type,
            owned_by=request.user,
            sort_order=request.data.get("sort_order") or WikiNode.DEFAULT_SORT_ORDER,
        )
        record_wiki_audit(node, request.user.id, "create")
        return Response(_serialize_node(node, request.user, EDITABLE), status=status.HTTP_201_CREATED)

    @transaction.atomic
    def patch(self, request, slug, node_id):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        workspace = Workspace.objects.select_for_update().get(id=workspace.id)
        node, access, nodes_by_id, explicit = _visible_node(workspace, request.user, node_id)
        if node is None:
            return _not_found()
        if node.is_root or not _is_creator(node, request.user):
            return Response({"error": "forbidden"}, status=status.HTTP_403_FORBIDDEN)

        if (
            node.critical_signers
            and workspace.owner_id != request.user.id
            and ({"name", "parent_id", "relative_to", "sort_order"} & request.data.keys())
        ):
            return Response({"error": "forbidden"}, status=status.HTTP_403_FORBIDDEN)

        previous_signers = node.critical_signers
        previous_name, previous_parent, previous_sort, previous_owner = (
            node.name,
            node.parent_id,
            node.sort_order,
            node.owned_by_id,
        )
        if "owned_by" in request.data:
            member_id = _as_uuid(request.data["owned_by"])
            if workspace.owner_id != request.user.id:
                return Response({"error": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
            if not _eligible_member(workspace, member_id):
                return Response({"error": "invalid_member"}, status=status.HTTP_400_BAD_REQUEST)
            node.owned_by_id = member_id
        if "critical_signers" in request.data:
            if workspace.owner_id != request.user.id:
                return Response({"error": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
            raw_signers = request.data["critical_signers"]
            if node.node_type != WikiNode.FILE or not isinstance(raw_signers, list):
                return Response({"error": "invalid_signers"}, status=status.HTTP_400_BAD_REQUEST)
            signers = {_as_uuid(value) for value in raw_signers}
            if any(
                signer is None or signer == workspace.owner_id or not _eligible_member(workspace, signer)
                for signer in signers
            ):
                return Response({"error": "invalid_signers"}, status=status.HTTP_400_BAD_REQUEST)
            signer_ids = sorted(str(signer) for signer in signers)
            node.critical_signers = signer_ids

        if "name" in request.data:
            name = (request.data.get("name") or "").strip()
            if not name or len(name) > 255:
                return Response({"error": "invalid"}, status=status.HTTP_400_BAD_REQUEST)
            node.name = name
        if "sort_order" in request.data:
            node.sort_order = request.data.get("sort_order")
        if "parent_id" in request.data:
            parent, parent_access, _, _ = _visible_node(workspace, request.user, request.data.get("parent_id"))
            if parent is None:
                return _not_found()
            if not _can_target_root(parent, request.user):
                return Response({"error": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
            if (
                parent.node_type != WikiNode.FOLDER
                or parent.archived_at
                or not can_create_child(parent_access)
                or parent.id == node.id
                or parent.id in _descendant_ids(node.id, nodes_by_id)
            ):
                return Response({"error": "invalid_parent"}, status=status.HTTP_400_BAD_REQUEST)
            node.parent = parent
        if "logo_props" in request.data and isinstance(request.data.get("logo_props"), dict):
            node.logo_props = request.data.get("logo_props")
        if node.node_type == WikiNode.FILE and not node.is_locked and not node.archived_at:
            if "color" in request.data:
                node.color = str(request.data.get("color") or "")[:255]
            if "view_props" in request.data and isinstance(request.data.get("view_props"), dict):
                node.view_props = request.data.get("view_props")
        relative_to = request.data.get("relative_to")
        position = request.data.get("position")
        ordered = None
        if relative_to is not None:
            target = next((item for item in nodes_by_id.values() if str(item.id) == str(relative_to)), None)
            if (
                target is None
                or not can_view(effective_access(target, request.user.id, nodes_by_id, explicit))
                or target.id == node.id
                or target.parent_id != node.parent_id
                or position not in ("before", "after")
            ):
                return Response({"error": "invalid_parent"}, status=400)
            ordered = sorted(
                (item for item in nodes_by_id.values() if item.parent_id == node.parent_id and item.id != node.id),
                key=lambda item: (item.sort_order, item.name),
            )
            index = next(i for i, item in enumerate(ordered) if item.id == target.id)
            ordered.insert(index + (position == "after"), node)
            node.sort_order = (ordered.index(node) + 1) * WikiNode.DEFAULT_SORT_ORDER
        if previous_signers != node.critical_signers:
            WikiChangeRequest.objects.filter(node=node, status__in=WikiChangeRequest.OPEN_STATUSES).update(approvals={})
        node.save()
        if ordered is not None:
            for index, sibling in enumerate(ordered, 1):
                if sibling.id != node.id:
                    WikiNode.objects.filter(id=sibling.id).update(sort_order=index * WikiNode.DEFAULT_SORT_ORDER)

        for changed, action in (
            (previous_name != node.name, "rename"),
            (previous_parent != node.parent_id or previous_sort != node.sort_order, "move"),
            (previous_owner != node.owned_by_id, "transfer"),
            (previous_signers != node.critical_signers, "set_signers" if node.critical_signers else "clear_signers"),
        ):
            if changed:
                record_wiki_audit(node, request.user.id, action)
        nodes_by_id[node.id] = node
        access = effective_access(node, request.user.id, nodes_by_id, explicit)
        return Response(_serialize_node(node, request.user, access, nodes_by_id), status=status.HTTP_200_OK)

    @transaction.atomic
    def delete(self, request, slug, node_id):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        workspace = Workspace.objects.select_for_update().get(id=workspace.id)
        node, _, nodes_by_id, _ = _visible_node(workspace, request.user, node_id)
        if node is None:
            return _not_found()
        if node.is_root or not _can_publish_or_delete(node, request.user, nodes_by_id):
            return Response({"error": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
        if node.critical_signers:
            change, created = WikiChangeRequest.objects.get_or_create(
                workspace=workspace,
                node=node,
                owned_by=request.user,
                is_deletion=True,
                status__in=WikiChangeRequest.OPEN_STATUSES,
                defaults={
                    "status": WikiChangeRequest.IN_REVIEW,
                    "submitted_at": timezone.now(),
                    "baseline_html": node.description_html,
                    "baseline_json": node.description_json,
                },
            )
            if created:
                from .changes import _notify_change

                _notify_change("submit", workspace, node, change, request.user)
            return Response(
                {"change_id": str(change.id)},
                status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
            )

        descendants = [nodes_by_id[item_id] for item_id in _descendant_ids(node.id, nodes_by_id)]
        if any(item.critical_signers for item in descendants):
            return Response({"error": "folder_has_critical_files"}, status=status.HTTP_409_CONFLICT)
        _trash_nodes([node, *descendants], request.user.id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class WikiNodeRestoreEndpoint(BaseAPIView):
    permission_classes = [WikiMemberPermission]

    @transaction.atomic
    def post(self, request, slug, node_id):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        workspace = Workspace.objects.select_for_update().get(id=workspace.id)
        node = _trash_queryset(workspace, request.user).filter(id=node_id).first()
        if node is None:
            return _not_found()
        parent = WikiNode.objects.filter(workspace=workspace, id=node.parent_id).first()
        if parent is None:
            return Response({"error": "parent_deleted"}, status=status.HTTP_400_BAD_REQUEST)
        node.deleted_at = None
        node.deleted_by = None
        node.save(update_fields=["deleted_at", "deleted_by", "updated_at"])
        record_wiki_audit(node, request.user.id, "restore")
        nodes_by_id = _load_nodes(workspace)
        access = effective_access(nodes_by_id[node.id], request.user.id, nodes_by_id, _explicit_map(workspace))
        return Response(
            {"id": str(node.id)} if not can_view(access) else _serialize_node(node, request.user, access, nodes_by_id)
        )


class WikiNodePermanentDeleteEndpoint(BaseAPIView):
    permission_classes = [WikiMemberPermission]

    def get(self, request, slug, node_id):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        if workspace.owner_id != request.user.id:
            return _not_found()
        node = _trash_queryset(workspace, request.user).filter(id=node_id).first()
        if node is None:
            return _not_found()
        return Response(
            {
                "name": node.name,
                "workspace_id": str(workspace.id),
                "description_html": node.description_html,
                "description_json": node.description_json,
            }
        )

    @transaction.atomic
    def delete(self, request, slug, node_id):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        workspace = Workspace.objects.select_for_update().get(id=workspace.id)
        if workspace.owner_id != request.user.id:
            return Response({"error": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
        nodes = WikiNode.all_objects.filter(workspace=workspace)
        descendants = []
        node = _trash_queryset(workspace, request.user).filter(id=node_id).first()
        if node is None:
            return _not_found()

        if node.node_type == WikiNode.FOLDER:
            nodes_by_id = {item.id: item for item in nodes}
            descendants = [nodes_by_id[item_id] for item_id in _descendant_ids(node.id, nodes_by_id)]
            if any(not item.deleted_at for item in descendants):
                return Response({"error": "folder_has_active_nodes"}, status=status.HTTP_409_CONFLICT)
        for item in [node, *descendants]:
            record_wiki_audit(item, request.user.id, "permanent_delete")
        node.delete(soft=False)
        return Response(status=status.HTTP_204_NO_CONTENT)


class WikiTrashEndpoint(BaseAPIView):
    permission_classes = [WikiMemberPermission]

    def get(self, request, slug):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        nodes = _trash_queryset(workspace, request.user).order_by("-deleted_at")
        return Response(
            [
                {
                    "id": str(node.id),
                    "parent_id": str(node.parent_id) if node.parent_id else None,
                    "name": node.name,
                    "node_type": node.node_type,
                    "deleted_at": node.deleted_at,
                    "can_preview": workspace.owner_id == request.user.id,
                }
                for node in nodes
            ],
            status=status.HTTP_200_OK,
        )


class WikiNodeAccessEndpoint(BaseAPIView):
    permission_classes = [WikiMemberPermission]

    def get(self, request, slug, node_id):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        node, _, nodes_by_id, explicit = _visible_node(workspace, request.user, node_id)
        if node is None:
            return _not_found()
        if node.is_root or not _is_creator(node, request.user):
            return Response({"error": "forbidden"}, status=status.HTTP_403_FORBIDDEN)

        memberships = WorkspaceMember.objects.filter(
            workspace=workspace,
            role__in=[ADMIN_ROLE, MEMBER_ROLE],
            is_active=True,
            member__is_bot=False,
        ).select_related("member")
        members = []
        for membership in memberships:
            member = membership.member
            if member.id == request.user.id:
                continue
            access_locked = member.id in (node.owned_by_id, workspace.owner_id)
            members.append(
                {
                    "id": str(member.id),
                    "display_name": member.display_name or member.email,
                    "email": member.email,
                    "explicit_access": explicit.get((node.id, member.id)),
                    "effective_access": EDITABLE
                    if access_locked
                    else effective_access(node, member.id, nodes_by_id, explicit),
                    "access_locked": access_locked,
                    "can_set_invisible": not access_locked and not has_ancestor_creator(node, member.id, nodes_by_id),
                }
            )
        return Response(members, status=status.HTTP_200_OK)

    @transaction.atomic
    def put(self, request, slug, node_id):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        workspace = Workspace.objects.select_for_update().get(id=workspace.id)
        node, _, nodes_by_id, explicit = _visible_node(workspace, request.user, node_id)
        if node is None:
            return _not_found()
        if node.is_root or not _is_creator(node, request.user):
            return Response({"error": "forbidden"}, status=status.HTTP_403_FORBIDDEN)

        if node.critical_signers and workspace.owner_id != request.user.id:
            return Response({"error": "forbidden"}, status=status.HTTP_403_FORBIDDEN)

        raw_member_id = request.data.get("member_id")
        access = request.data.get("access")
        try:
            member_id = UUID(str(raw_member_id))
        except (TypeError, ValueError):
            return Response({"error": "invalid_member"}, status=status.HTTP_400_BAD_REQUEST)
        if access == INVISIBLE and has_ancestor_creator(node, member_id, nodes_by_id):
            return Response({"error": "ancestor_creator"}, status=status.HTTP_400_BAD_REQUEST)
        if member_id == request.user.id or not _eligible_member(workspace, member_id):
            return Response({"error": "invalid_member"}, status=status.HTTP_400_BAD_REQUEST)
        if not User.objects.filter(id=member_id).exists():
            return Response({"error": "invalid_member"}, status=status.HTTP_400_BAD_REQUEST)

        if member_id in (node.owned_by_id, workspace.owner_id):
            return Response({"error": "fixed_access"}, status=status.HTTP_403_FORBIDDEN)

        if access is None:
            WikiNodePermission.objects.filter(node=node, member_id=member_id).delete()
        elif access not in (INVISIBLE, VISIBLE, EDITABLE):
            return Response({"error": "invalid"}, status=status.HTTP_400_BAD_REQUEST)
        else:
            permission = WikiNodePermission.objects.filter(node=node, member_id=member_id).first()
            if permission is None:
                permission = WikiNodePermission.all_objects.filter(node=node, member_id=member_id).first()
            if permission is None:
                WikiNodePermission.objects.create(
                    workspace=workspace,
                    node=node,
                    member_id=member_id,
                    access=access,
                )
            else:
                permission.access = access
                permission.deleted_at = None
                permission.save(update_fields=["access", "deleted_at", "updated_at"])

        explicit = _explicit_map(workspace)
        record_wiki_audit(node, request.user.id, "set_access")
        effective = effective_access(node, member_id, nodes_by_id, explicit)
        if can_view(effective):
            from plane.utils.wiki_notify import notify_wiki

            notify_wiki(workspace, node, member_id, request.user, "access")
        return Response(
            {
                "member_id": str(member_id),
                "explicit_access": explicit.get((node.id, member_id)) if access is not None else None,
                "effective_access": effective,
            },
            status=status.HTTP_200_OK,
        )
