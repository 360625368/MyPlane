# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only

from urllib.parse import urlsplit
from uuid import UUID

from celery import shared_task
from django.conf import settings
from django.db.models import Q
from django.utils.html import strip_tags

from plane.bgtasks.notification_task import get_new_comment_mentions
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
    "comment.activity.created": ("notify_comment", "评论中有人 @ 你"),
    "comment.activity.updated": ("notify_comment", "评论中有人 @ 你"),
    "issue.activity.created": ("notify_created", "已创建"),
    "issue.activity.updated": ("notify_updated", "已修改"),
    "issue.activity.deleted": ("notify_deleted", "已删除"),
}


def queue_work_item_notification(event, issue_id, project_id, actor_id, changes, *, activity=None):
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
    is_comment = field == "notify_comment"
    if is_comment:
        if not activity or not activity.issue_comment_id or issue.deleted_at:
            return
        recipients = set()
        for value in get_new_comment_mentions(activity.new_value, activity.old_value):
            try:
                recipients.add(UUID(value))
            except ValueError:
                continue
        recipients = {user for user in recipients if str(user) != str(actor_id)}
        recipients = list(
            ProjectMember.objects.filter(project_id=project_id, is_active=True, member_id__in=recipients)
            .filter(Q(role__gte=15) | Q(project__guest_view_all_features=True) | Q(member_id=issue.created_by_id))
            .values_list("member_id", flat=True)
        )
    else:
        # Deletion cascades soft-delete assignee rows asynchronously; retain the deleted item's assignees.
        assignments = IssueAssignee.all_objects if event == "issue.activity.deleted" else IssueAssignee.objects
        assignments = assignments.filter(issue_id=issue.id)
        if actor_id:
            assignments = assignments.exclude(assignee_id=actor_id)
        if event == "issue.activity.deleted" and issue.deleted_at:
            assignments = assignments.filter(Q(deleted_at__isnull=True) | Q(deleted_at__gte=issue.deleted_at))
        recipients = list(assignments.values_list("assignee_id", flat=True).distinct())
    if not recipients:
        return
    actor = User.objects.filter(pk=actor_id).first()
    actor_name = (actor.display_name or actor.email) if actor else "未知用户"

    def literal(value, limit=80):
        # Keep user text from injecting links, mentions or markup into the template.
        value = " ".join(str(value).split())[:limit]
        for source, target in (
            ("<", "＜"),
            (">", "＞"),
            ("[", "［"),
            ("]", "］"),
            ("*", "＊"),
            ("`", "｀"),
            ("_", "＿"),
            ("@", "＠"),
            ("\\", "＼"),
        ):
            value = value.replace(source, target)
        return value

    priority_names = {"urgent": "紧急", "high": "高", "medium": "中", "low": "低", "none": "无"}
    text = (
        f"### Work item {label}\n"
        f"**{literal(issue.project.identifier, 20)}-{issue.sequence_id} · {literal(issue.name)}**\n\n"
        f"**触发人：{literal(actor_name, 40)}**\n"
        f"> 项目：{literal(issue.project.name, 50)}\n"
        f"> 状态：{literal(issue.state.name if issue.state else '—', 30)}\n"
        f"> 优先级：{priority_names.get(issue.priority, '无')}\n"
        f"> 截止日期：{issue.target_date or '未设置'}"
    )
    if changes and not is_comment:
        field_names = {
            "name": "标题",
            "description": "正文",
            "description_html": "正文",
            "state": "状态",
            "priority": "优先级",
            "assignees": "被指派成员",
            "target_date": "截止日期",
            "start_date": "开始日期",
            "labels": "标签",
            "parent": "父任务",
        }
        text += "\n\n**变更内容**：" + "、".join(
            literal(field_names.get(field, field), 25) for field in sorted(set(changes))[:8]
        )
    footer = ""
    base = (settings.APP_BASE_URL or settings.WEB_URL or "").rstrip("/")
    if base and urlsplit(base).scheme in ("http", "https") and event != "issue.activity.deleted":
        footer = (
            f"\n\n[查看 Work item 详情]({base}/{issue.workspace.slug}/projects/{issue.project_id}/issues/{issue.id})"
        )
    body = activity.new_value if is_comment else issue.description_html
    summary = literal(strip_tags(body or ""), 600)
    if summary:
        prefix = "\n\n**评论内容**\n" if is_comment else "\n\n**内容摘要**\n"
        budget = 2048 - len((text + prefix + footer).encode("utf-8")) - len("…".encode("utf-8"))
        if budget > 0:
            shortened = summary.encode("utf-8")[:budget].decode("utf-8", errors="ignore")
            text += prefix + shortened + ("…" if shortened != summary else "")
    text += footer
    deliver_work_item_notification.delay(
        str(issue.workspace_id),
        str(project_id),
        event,
        [str(value) for value in recipients],
        text.encode("utf-8")[:2048].decode("utf-8", errors="ignore"),
        str(actor_id) if actor_id else None,
    )


@shared_task
def deliver_work_item_notification(workspace_id, project_id, event, recipients, content, actor_id=None):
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
            member_id__in={str(value) for value in recipients if str(value) != str(actor_id)},
        )
        .filter(member_id__in=active_members)
        .filter(member_id__in=project_members)
    )
    for binding in bindings:
        try:
            send_member_message(config, binding, content, message_type="markdown")
        except Exception as exc:
            # A failed recipient must not block others; ambiguous sends are never retried.
            log_exception(exc)
