# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only

from urllib.parse import urlsplit

from celery import shared_task
from django.conf import settings
from django.db.models import Q
from django.utils.html import strip_tags

from plane.db.models import (
    WeComIntegration,
    WeComMemberBinding,
    Issue,
    IssueAssignee,
    ProjectMember,
    WorkspaceMember,
    User,
)
from plane.utils.wecom import send_member_message
from plane.utils.exception_logger import log_exception

EVENTS = {
    "issue.activity.created": ("notify_created", "已创建"),
    "issue.activity.updated": ("notify_updated", "已修改"),
    "issue.activity.deleted": ("notify_deleted", "已删除"),
}


def queue_work_item_notification(event, issue_id, project_id, actor_id, changes):
    """Snapshot recipients and content before the delivery task runs."""
    if event not in EVENTS or (event == "issue.activity.updated" and not changes):
        return
    issue = (
        Issue.all_objects.select_related("project", "workspace", "state")
        .filter(pk=issue_id, project_id=project_id)
        .first()
    )
    if not issue or issue.is_draft:
        return
    field, label = EVENTS[event]
    if not WeComIntegration.objects.filter(workspace_id=issue.workspace_id, enabled=True, **{field: True}).exists():
        return
    # Deletion cascades soft-delete assignee rows asynchronously; retain the deleted item's assignees.
    assignments = IssueAssignee.all_objects if event == "issue.activity.deleted" else IssueAssignee.objects
    assignments = assignments.filter(issue_id=issue.id)
    if event == "issue.activity.deleted" and issue.deleted_at:
        assignments = assignments.filter(Q(deleted_at__isnull=True) | Q(deleted_at__gte=issue.deleted_at))
    recipients = list(assignments.values_list("assignee_id", flat=True).distinct())
    if not recipients:
        return
    actor = User.objects.filter(pk=actor_id).first()
    text = (
        f"Work item {label}\n{issue.project.identifier}-{issue.sequence_id} {issue.name}\n"
        f"项目：{issue.project.name}\n状态：{issue.state.name if issue.state else '—'}\n"
        f"优先级：{issue.priority}\n截止日期：{issue.target_date or '—'}\n"
        f"操作人：{(actor.display_name or actor.email) if actor else '—'}"
    )
    if changes:
        text += "\n变更字段：" + "、".join(sorted(set(changes)))
    summary = strip_tags(issue.description_html or "").strip()
    if summary:
        text += "\n摘要：" + summary[:600]
    # Use the configured instance URL, never a request-supplied host.
    base = (settings.APP_BASE_URL or settings.WEB_URL or "").rstrip("/")
    if base and urlsplit(base).scheme in ("http", "https") and event != "issue.activity.deleted":
        text += f"\n{base}/{issue.workspace.slug}/projects/{issue.project_id}/issues/{issue.id}"
    deliver_work_item_notification.delay(
        str(issue.workspace_id),
        str(project_id),
        event,
        [str(value) for value in recipients],
        text.encode("utf-8")[:2048].decode("utf-8", errors="ignore"),
    )


@shared_task
def deliver_work_item_notification(workspace_id, project_id, event, recipients, content):
    if event not in EVENTS:
        return
    field, _ = EVENTS[event]
    config = WeComIntegration.objects.filter(workspace_id=workspace_id, enabled=True, **{field: True}).first()
    if not config:
        return
    active_members = WorkspaceMember.objects.filter(
        workspace_id=workspace_id,
        is_active=True,
        member__is_active=True,
        member__is_bot=False,
    ).values_list("member_id", flat=True)
    project_members = ProjectMember.objects.filter(
        workspace_id=workspace_id,
        project_id=project_id,
        is_active=True,
    ).values_list("member_id", flat=True)
    bindings = (
        WeComMemberBinding.objects.filter(
            integration=config,
            member_id__in=set(recipients),
        )
        .filter(member_id__in=active_members)
        .filter(member_id__in=project_members)
    )
    for binding in bindings:
        try:
            send_member_message(config, binding, content)
        except Exception as exc:
            # A failed recipient must not block others; ambiguous sends are never retried.
            log_exception(exc)
