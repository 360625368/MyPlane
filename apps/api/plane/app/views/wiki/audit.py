# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.db import transaction
from django.utils.dateparse import parse_date
from rest_framework.response import Response

from plane.app.views.base import BaseAPIView
from plane.db.models import WikiAuditDelegate, WikiAuditEvent, Workspace, User

from .base import WikiMemberPermission, _as_uuid, _eligible_member, _workspace_or_404


class WikiAuditEndpoint(BaseAPIView):
    permission_classes = [WikiMemberPermission]
    allow_delegate = False

    def get(self, request, slug):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        owner = workspace.owner_id == request.user.id
        delegates = WikiAuditDelegate.objects.filter(workspace=workspace, owner_id=workspace.owner_id)
        if not owner and not (self.allow_delegate and delegates.filter(member_id=request.user.id).exists()):
            return Response({"error": "forbidden"}, status=403)

        events = WikiAuditEvent.objects.filter(workspace=workspace).order_by("-created_at", "-id")
        try:
            page = int(request.query_params.get("page", "1"))
            if not 1 <= page <= 100_000_000:
                raise ValueError
            if node := request.query_params.get("node_id"):
                node_id = _as_uuid(node)
                if node_id is None:
                    raise ValueError
                events = events.filter(node_id=node_id)
            for key, lookup in (("from_date", "created_at__date__gte"), ("to_date", "created_at__date__lte")):
                if value := request.query_params.get(key):
                    date = parse_date(value)
                    if date is None:
                        raise ValueError
                    events = events.filter(**{lookup: date})
        except ValueError:
            return Response({"error": "invalid_filters"}, status=400)

        start = (page - 1) * 20
        rows = list(events.values("id", "node_id", "node_name", "actor_id", "action", "created_at")[start : start + 21])
        actors = dict(User.objects.filter(id__in={row["actor_id"] for row in rows}).values_list("id", "display_name"))
        for row in rows:
            row["actor_name"] = actors.get(row["actor_id"])
        payload = {"results": rows[:20], "next_page": page + 1 if len(rows) > 20 else None}
        if owner and not self.allow_delegate:
            payload["delegate_id"] = delegates.values_list("member_id", flat=True).first()
        return Response(payload)

    @transaction.atomic
    def put(self, request, slug):
        workspace, error = _workspace_or_404(slug)
        if error:
            return error
        workspace = Workspace.objects.select_for_update().get(id=workspace.id)
        if workspace.owner_id != request.user.id:
            return Response({"error": "forbidden"}, status=403)
        if "member_id" not in request.data:
            return Response({"error": "invalid_member"}, status=400)
        raw = request.data["member_id"]
        if raw is None:
            WikiAuditDelegate.objects.filter(workspace=workspace).delete()
        else:
            member_id = _as_uuid(raw)
            if member_id is None or member_id == workspace.owner_id or not _eligible_member(workspace, member_id):
                return Response({"error": "invalid_member"}, status=400)
            WikiAuditDelegate.objects.update_or_create(
                workspace=workspace, defaults={"owner_id": workspace.owner_id, "member_id": member_id}
            )
        return Response(status=204)
