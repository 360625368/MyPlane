# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from hashlib import sha256
import json
from uuid import uuid4

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from plane.app.views.base import BaseAPIView
from plane.db.models import WikiChangeRequest, WikiNode, WikiNodeVersion, Workspace
from plane.utils.wiki_audit import record_wiki_audit
from plane.utils.content_validator import validate_html_content
from plane.utils.wiki_access import EDITABLE, can_view
from plane.utils.wiki_merge import apply_resolutions, plan_merge, same_wiki_html
from plane.utils.wiki_notify import notify_wiki
from plane.utils.wiki_patch import WikiPatchError, ensure_wiki_block_ids, patch_wiki_blocks
from plane.utils.wiki_version import mark_conflicting_change_requests, record_wiki_version

from .base import (
    WikiMemberPermission,
    _can_publish_or_delete,
    _can_review,
    _explicit_map,
    _load_nodes,
    _not_found,
    _trash_nodes,
    _workspace_or_404,
    effective_access,
)


def _notify_change(action, workspace, node, change, user):
    if action == "submit":
        recipients = {node.owned_by_id}
        if node.critical_signers:
            recipients.update([workspace.owner_id, *node.critical_signers])
        for recipient in {str(item) for item in recipients if item is not None}:
            notify_wiki(workspace, node, recipient, user, "submitted")
    elif action == "return":
        notify_wiki(workspace, node, change.owned_by_id, user, "returned")
    elif action == "merge":
        notify_wiki(workspace, node, change.owned_by_id, user, "merged")
    elif action == "close":
        notify_wiki(workspace, node, change.owned_by_id, user, "closed")


def _clean_description(data):
    html = data.get("description_html", "<p></p>") or "<p></p>"
    valid, message, clean_html = validate_html_content(html)
    if not valid:
        return None, None, Response({"error": message or "invalid"}, status=status.HTTP_400_BAD_REQUEST)
    description_json = data.get("description_json", {})
    if description_json is None:
        description_json = {}
    if not isinstance(description_json, (dict, list)):
        return None, None, Response({"error": "invalid"}, status=status.HTTP_400_BAD_REQUEST)
    return clean_html or "<p></p>", description_json, None


def _file_for_changes(workspace, user, node_id, *, metadata_only=False):
    if metadata_only:
        nodes = {
            item.id: item
            for item in WikiNode.objects.filter(workspace=workspace)
            .select_related("workspace")
            .defer("description_html", "description_json", "description_stripped")
        }
    else:
        nodes = _load_nodes(workspace)
    node = nodes.get(node_id)
    if node is None or node.node_type != WikiNode.FILE:
        return None, None, None
    access = effective_access(node, user.id, nodes, _explicit_map(workspace))
    if not can_view(access) and not WikiChangeRequest.objects.filter(node=node, owned_by=user).exists():
        return None, None, None
    return node, access, nodes


def _required_approvers(node):
    return {str(node.workspace.owner_id), *node.critical_signers} if node.critical_signers else set()


def _load_request(node, user, change_id):
    change = WikiChangeRequest.objects.filter(node=node, id=change_id).select_related("owned_by").first()
    if change is None:
        return None
    if change.owned_by_id == user.id or (
        _can_review(node, user) and (_can_publish_or_delete(node, user) or change.status in REVIEW_STATUSES)
    ):
        return change
    return None


REVIEW_STATUSES = (WikiChangeRequest.IN_REVIEW, WikiChangeRequest.CONFLICT)


def _approval_basis(change, node):
    return sha256(
        json.dumps(
            [
                str(change.id),
                change.is_deletion,
                sorted(_required_approvers(node)),
                node.description_html,
                node.description_json,
                change.description_html,
                change.description_json,
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()


def _proposal(change, node):
    if node.critical_signers and change.approvals and change.approvals.get("basis") == _approval_basis(change, node):
        return change.approvals
    return {}


def _merge_plan(change, node, proposal=None):
    proposal = proposal or {}
    # Match the publish path: unchanged published HTML needs no three-way reconciliation.
    use_current_baseline = bool(proposal) or same_wiki_html(change.baseline_html, node.description_html)
    return plan_merge(
        node.description_json if use_current_baseline else change.baseline_json,
        node.description_html if use_current_baseline else change.baseline_html,
        node.description_json,
        node.description_html,
        proposal.get("json", change.description_json),
        proposal.get("html", change.description_html),
    )


def _merged_details(changes):
    """Historical before/after for merged requests, using the published version when it still exists."""
    merged = [change for change in changes if change.status == WikiChangeRequest.MERGED and not change.is_deletion]
    if not merged:
        return {}
    versions = WikiNodeVersion.objects.filter(change_request_id__in=[change.id for change in merged]).order_by(
        "-last_saved_at"
    )
    after_by_change = {}
    for version in versions:
        after_by_change.setdefault(version.change_request_id, version)
    history = WikiNodeVersion.objects.filter(node_id__in={change.node_id for change in merged}).order_by(
        "-last_saved_at"
    )
    by_node = {}
    for version in history:
        by_node.setdefault(version.node_id, []).append(version)
    details = {}
    for change in merged:
        after = after_by_change.get(change.id)
        if after is None:
            before_json, before_html = change.baseline_json, change.baseline_html
            after_json, after_html = change.description_json, change.description_html
        else:
            previous = next(
                (
                    version
                    for version in by_node.get(change.node_id, [])
                    if version.id != after.id and version.last_saved_at < after.last_saved_at
                ),
                None,
            )
            before_json = previous.description_json if previous else change.baseline_json
            before_html = previous.description_html if previous else change.baseline_html
            after_json, after_html = after.description_json, after.description_html
        details[change.id] = plan_merge(
            before_json,
            before_html,
            before_json,
            before_html,
            after_json,
            after_html,
        )
    return details


def _serialize_change(
    change, node, user, access, merge_detail=None, *, nodes_by_id=None, include_content=True, count_conflicts=True
):
    change_status = change.status
    author = change.owned_by_id == user.id
    publisher = _can_publish_or_delete(node, user, nodes_by_id)
    reviewer = publisher or str(user.id) in node.critical_signers
    required = _required_approvers(node)
    active = not node.is_locked and not node.archived_at
    editable_author = author and active and not change.is_deletion
    editable_statuses = (WikiChangeRequest.DRAFT, WikiChangeRequest.CHANGES_REQUESTED)
    open_status = change_status in WikiChangeRequest.OPEN_STATUSES
    proposal = _proposal(change, node) if open_status or include_content else {}
    votes = (change.approvals if change_status == WikiChangeRequest.MERGED else proposal).get("users", [])
    can_merge = str(user.id) in required and str(user.id) not in votes if required else publisher
    summary = {
        "id": str(change.id),
        "status": change_status,
        "is_author": author,
        "is_deletion": change.is_deletion,
        "is_critical": bool(required),
        "approval_count": len(votes),
        "required_approvals": len(required),
        "approval_basis": proposal.get("id"),
        "can_edit": editable_author and change_status in editable_statuses,
        "can_submit": (editable_author or (author and change.is_deletion)) and change_status in editable_statuses,
        "can_withdraw": author and change_status in REVIEW_STATUSES,
        "can_close": (author or publisher) and open_status,
        "can_return": publisher and active and not change.is_deletion and change_status in REVIEW_STATUSES,
        "can_merge": can_merge and (active or change.is_deletion) and change_status in REVIEW_STATUSES,
    }
    merge_plan = None
    if (
        (include_content or count_conflicts)
        and (reviewer or (author and can_view(access)))
        and not change.is_deletion
        and change_status != WikiChangeRequest.MERGED
    ):
        merge_plan = _merge_plan(change, node, proposal)
    if include_content or count_conflicts:
        summary["conflict_count"] = len(merge_plan["conflicts"]) if merge_plan else 0
    if not include_content:
        return summary
    return {
        **summary,
        "node_id": str(node.id),
        "owned_by": str(change.owned_by_id),
        "author_name": change.owned_by.display_name or change.owned_by.email,
        "approved_html": proposal.get("html") if reviewer and not change.is_deletion else None,
        "approved_json": proposal.get("json") if reviewer and not change.is_deletion else None,
        "review_comment": change.review_comment,
        "description_html": change.description_html,
        "description_json": change.description_json,
        "submitted_at": change.submitted_at,
        "updated_at": change.updated_at,
        "merge_plan": merge_plan,
        "merge_detail": merge_detail,
    }


def _change_response(request, change, node, access, status_code=status.HTTP_200_OK):
    return Response(
        _serialize_change(
            change, node, request.user, access, include_content=request.data.get("include_content") is not False
        ),
        status=status_code,
    )


class WikiChangeRequestEndpoint(BaseAPIView):
    permission_classes = [WikiMemberPermission]

    def get(self, request, slug, node_id):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        summary_only = request.query_params.get("view") == "summary"
        node, access, nodes_by_id = _file_for_changes(workspace, request.user, node_id, metadata_only=summary_only)
        if node is None:
            return _not_found()
        changes = WikiChangeRequest.objects.filter(node=node).select_related("owned_by")
        if not _can_publish_or_delete(node, request.user, nodes_by_id):
            allowed = Q(owned_by=request.user)
            if str(request.user.id) in node.critical_signers:
                allowed |= Q(status__in=REVIEW_STATUSES)
            changes = changes.filter(allowed)
        if summary_only:
            changes = changes.defer("baseline_html", "baseline_json", "description_html", "description_json")
        open_changes = changes.filter(status__in=WikiChangeRequest.OPEN_STATUSES)
        history = changes.exclude(status__in=WikiChangeRequest.OPEN_STATUSES)[:50]
        changes = sorted([*open_changes, *history], key=lambda change: change.updated_at, reverse=True)
        if summary_only:
            return Response(
                [
                    {
                        **_serialize_change(
                            change,
                            node,
                            request.user,
                            access,
                            nodes_by_id=nodes_by_id,
                            include_content=False,
                            count_conflicts=False,
                        ),
                        "author_name": change.owned_by.display_name or change.owned_by.email,
                        "submitted_at": change.submitted_at,
                        "updated_at": change.updated_at,
                    }
                    for change in changes
                ]
            )
        if request.query_params.get("include_content") == "false":
            try:
                page = int(request.query_params.get("page", "1"))
            except ValueError:
                page = 0
            if page < 1:
                return Response({"error": "invalid_page"}, status=status.HTTP_400_BAD_REQUEST)
            page_size = 3
            start = (page - 1) * page_size
            return Response(
                {
                    "results": [
                        {
                            "id": str(change.id),
                            "status": change.status,
                            "owned_by": str(change.owned_by_id),
                            "submitted_at": change.submitted_at,
                            "updated_at": change.updated_at,
                            "conflict_count": _serialize_change(
                                change, node, request.user, access, nodes_by_id=nodes_by_id, include_content=False
                            )["conflict_count"],
                        }
                        for change in changes[start : start + page_size]
                    ],
                    "next_page": page + 1 if len(changes) > start + page_size else None,
                }
            )
        details = _merged_details(changes) if can_view(access) else {}
        return Response(
            [
                _serialize_change(change, node, request.user, access, details.get(change.id), nodes_by_id=nodes_by_id)
                for change in changes
            ],
            status=status.HTTP_200_OK,
        )

    @transaction.atomic
    def post(self, request, slug, node_id):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        workspace = Workspace.objects.select_for_update().get(id=workspace.id)
        node, access, _ = _file_for_changes(workspace, request.user, node_id)
        if node is None:
            return _not_found()
        if node.is_locked:
            return Response({"error": "locked"}, status=status.HTTP_400_BAD_REQUEST)
        if node.archived_at:
            return Response({"error": "archived"}, status=status.HTTP_400_BAD_REQUEST)

        existing = (
            WikiChangeRequest.objects.filter(
                node=node,
                owned_by=request.user,
                is_deletion=False,
                status__in=WikiChangeRequest.OPEN_STATUSES,
            )
            .select_related("owned_by")
            .first()
        )
        if existing:
            return _change_response(request, existing, node, access)

        if access != EDITABLE or (not node.critical_signers and _can_publish_or_delete(node, request.user)):
            return Response({"error": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
        change = WikiChangeRequest.objects.create(
            workspace=workspace,
            node=node,
            owned_by=request.user,
            status=WikiChangeRequest.DRAFT,
            baseline_html=node.description_html,
            baseline_json=node.description_json,
            description_html=node.description_html,
            description_json=node.description_json,
        )
        change = WikiChangeRequest.objects.select_related("owned_by").get(id=change.id)
        return _change_response(request, change, node, access, status.HTTP_201_CREATED)


class WikiChangeRequestDetailEndpoint(BaseAPIView):
    permission_classes = [WikiMemberPermission]

    def get(self, request, slug, node_id, change_id):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        node, access, nodes_by_id = _file_for_changes(workspace, request.user, node_id)
        change = _load_request(node, request.user, change_id) if node else None
        if change is None:
            return _not_found()
        detail = _merged_details([change]).get(change.id) if can_view(access) else None
        return Response(_serialize_change(change, node, request.user, access, detail, nodes_by_id=nodes_by_id))

    @transaction.atomic
    def patch(self, request, slug, node_id, change_id):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        workspace = Workspace.objects.select_for_update().get(id=workspace.id)
        node, access, _ = _file_for_changes(workspace, request.user, node_id)
        if node is None:
            return _not_found()
        change = _load_request(node, request.user, change_id)
        if change is None:
            return _not_found()
        if not _serialize_change(change, node, request.user, access, include_content=False, count_conflicts=False)[
            "can_edit"
        ]:
            return Response({"error": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
        if "edits" in request.data:
            try:
                html, description_json = patch_wiki_blocks(
                    change.description_html, change.description_json, request.data["edits"]
                )
            except WikiPatchError as exc:
                return Response(exc.as_response(), status=status.HTTP_400_BAD_REQUEST)
        else:
            html, description_json, invalid = _clean_description(request.data)
            if invalid:
                return invalid
        change.approvals = {}
        change.description_html = html
        change.description_json = description_json
        change.save()
        return _change_response(request, change, node, access)

    @transaction.atomic
    def post(self, request, slug, node_id, change_id):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        workspace = Workspace.objects.select_for_update().get(id=workspace.id)
        node, access, _ = _file_for_changes(workspace, request.user, node_id)
        if node is None or node.node_type != WikiNode.FILE:
            return _not_found()
        change = _load_request(node, request.user, change_id)
        if change is None:
            return _not_found()
        action = request.data.get("action")
        payload = _serialize_change(change, node, request.user, access, include_content=False, count_conflicts=False)
        if action == "submit" and payload["can_submit"]:
            change.status = WikiChangeRequest.IN_REVIEW
            change.submitted_at = timezone.now()
        elif action == "withdraw" and payload["can_withdraw"]:
            change.status = WikiChangeRequest.DRAFT
        elif action == "close" and payload["can_close"]:
            change.status = WikiChangeRequest.CLOSED
            change.closed_at = timezone.now()
        elif action == "return" and payload["can_return"]:
            comment = (request.data.get("comment") or "").strip()
            if not comment:
                return Response({"error": "invalid"}, status=status.HTTP_400_BAD_REQUEST)
            change.status = WikiChangeRequest.CHANGES_REQUESTED
            change.review_comment = comment[:4000]
            record_wiki_audit(node, request.user.id, "return")
        elif action == "merge" and payload["can_merge"]:
            return self._merge(request, workspace, node, access, change)
        elif (
            action == "merge"
            and change.status in REVIEW_STATUSES
            and not node.critical_signers
            and _can_publish_or_delete(node, request.user)
            and (node.is_locked or node.archived_at)
        ):
            return Response({"error": "locked" if node.is_locked else "archived"}, status=status.HTTP_400_BAD_REQUEST)
        else:
            return Response({"error": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
        change.approvals = {}
        change.save()
        _notify_change(action, workspace, node, change, request.user)
        return _change_response(request, change, node, access)

    def _merge(self, request, workspace, node, access, change):
        required = _required_approvers(node)
        proposal = _proposal(change, node)
        if proposal:
            if request.data.get("approval_basis") != proposal["id"]:
                return Response({"error": "conflict"}, status=status.HTTP_409_CONFLICT)
            merged_html, merged_json = proposal["html"], proposal["json"]
        elif request.data.get("approval_basis"):
            return Response({"error": "conflict"}, status=status.HTTP_409_CONFLICT)
        elif change.is_deletion:
            merged_html, merged_json = node.description_html, node.description_json
        else:
            edited_html, edited_json, invalid = (None, None, None)
            if "description_html" in request.data and "description_json" in request.data:
                edited_html, edited_json, invalid = _clean_description(request.data)
                if invalid:
                    return invalid
            if same_wiki_html(change.baseline_html, node.description_html):
                merged_html = edited_html if edited_html is not None else change.description_html
                merged_json = edited_json if edited_json is not None else change.description_json
            else:
                plan = plan_merge(
                    change.baseline_json,
                    change.baseline_html,
                    node.description_json,
                    node.description_html,
                    change.description_json,
                    change.description_html,
                )
                if plan["conflicts"]:
                    applied = apply_resolutions(plan, request.data.get("resolutions"))
                    if applied is None:
                        if change.status != WikiChangeRequest.CONFLICT:
                            change.status = WikiChangeRequest.CONFLICT
                            change.save(update_fields=["status", "updated_at"])
                        payload = {"error": "conflict", "conflict_count": len(plan["conflicts"])}
                        if request.data.get("include_content") is not False:
                            payload["merge_plan"] = plan
                        return Response(payload, status=status.HTTP_409_CONFLICT)
                    merged_json, merged_html = applied
                    if edited_html is not None:
                        merged_html, merged_json = edited_html, edited_json
                elif edited_html is not None:
                    merged_html, merged_json = edited_html, edited_json
                else:
                    merged_html = plan["html"]
                    merged_json = plan["json"]

        if required:
            votes = {*proposal.get("users", []), str(request.user.id)}
            change.approvals = {
                "id": proposal.get("id") or str(uuid4()),
                "basis": _approval_basis(change, node),
                "users": sorted(votes),
                "html": merged_html,
                "json": merged_json,
            }
            if not required <= votes:
                change.save(update_fields=["approvals", "updated_at"])
                return _change_response(request, change, node, access)

        if change.is_deletion:
            _trash_nodes([node], change.owned_by_id, actor_id=request.user.id)
        else:
            previous_html = node.description_html
            node.description_html, node.description_json = ensure_wiki_block_ids(merged_html, merged_json)
            node.save()
            record_wiki_version(node, previous_html, request.user.id, change_request=change)

        record_wiki_audit(node, request.user.id, "merge")
        change.status = WikiChangeRequest.MERGED
        change.merged_at = timezone.now()
        change.save()
        if not change.is_deletion:
            mark_conflicting_change_requests(node)
            _notify_change("merge", workspace, node, change, request.user)
        return _change_response(request, change, node, access)
