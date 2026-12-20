# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import re
import unicodedata
from html import unescape
from functools import wraps

from crum import get_current_user
from django.utils.html import strip_tags

from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError

from plane.db.models import (
    Issue,
    IssueAssignee,
    IssueLabel,
    Label,
    Module,
    ModuleIssue,
    Project,
    ProjectMember,
    State,
    WorkspaceMember,
)

MESSAGES = {
    "one_assignee_required": "请选择且只选择 1 位负责人。",
    "acceptance_criteria_required": "顶层工作项必须填写验收标准，请写清做到什么算完。",
}
PLACEHOLDERS = {
    "todo",
    "tbd",
    "tba",
    "na",
    "none",
    "null",
    "placeholder",
    "done",
    "待定",
    "待补",
    "待补充",
    "待填写",
    "待完善",
    "待确认",
    "暂无",
    "无",
    "略",
    "占位",
    "占位符",
    "验收标准",
    "暂无验收标准",
    "请输入验收标准",
    "请填写验收标准",
}


def validate_issue_requirements(data, instance=None, *, assignee_field="assignees"):
    if assignee_field in data:
        count = len(set(data[assignee_field]))
    else:
        count = IssueAssignee.objects.filter(issue=instance).count() if instance is not None else 0
    parent = data.get("parent", instance.parent_id if instance is not None else None)
    criteria = data.get("acceptance_criteria", instance.acceptance_criteria if instance is not None else "")
    normalized = re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", unescape(strip_tags(criteria or "")))).casefold()
    errors = []
    if count != 1:
        errors.append("one_assignee_required")
    if parent is None and (
        len(normalized) < 2 or not any(char.isalpha() for char in normalized) or normalized in PLACEHOLDERS
    ):
        errors.append("acceptance_criteria_required")
    if errors:
        raise ValidationError({"error": "".join(MESSAGES[code] for code in errors), "issue_requirements": errors})


def validate_intake_requirements(issue_data, project_id):
    raw_assignees = issue_data.get("assignees", issue_data.get("assignee_ids", []))
    ids = serializers.ListField(child=serializers.UUIDField()).run_validation(raw_assignees)
    if len(ids) != 1:
        ids = []
    assignees = list(
        ProjectMember.objects.filter(
            project_id=project_id, member_id__in=ids, role__gte=15, is_active=True
        ).values_list("member_id", flat=True)
    )
    criteria = serializers.CharField(allow_blank=True).run_validation(issue_data.get("acceptance_criteria", ""))
    data = {"assignees": assignees, "acceptance_criteria": criteria}
    validate_issue_requirements(data)
    return criteria, assignees[0]


TYPE_LABELS = {"程序", "Agent", "数据", "运行环境", "文件"}
MESSAGES.update(
    {
        "delivery_label_required": "请选一个类型标签：程序、Agent、数据、运行环境、文件。不是交付物的事不建工作项。",
        "delivery_label_multiple": "一个工作项只装一个交付物，只能打一个类型标签。",
        "delivery_module_required": "请把工作项挂到所属模块（工段或产线）下。",
    }
)


def delivery_error(code, *, lead=None):
    message = f"只有该模块负责人可以新建交付物，请联系 {lead}。" if lead else MESSAGES[code]
    detail = {"error": message, "issue_requirements": [code]}
    if lead:
        detail["module_lead_name"] = lead
    raise ValidationError(detail)


def validate_delivery_labels(label_ids, project_id):
    label_ids = set(label_ids)
    if len(label_ids) > 1:
        delivery_error("delivery_label_multiple")
    if not Label.objects.filter(pk__in=label_ids, project_id=project_id, name__in=TYPE_LABELS).exists():
        delivery_error("delivery_label_required")


def delivery_modules(project_id, module_ids):
    module_ids = set(module_ids or [])
    modules = list(
        Module.objects.filter(project_id=project_id, pk__in=module_ids).select_related("lead").order_by("id")
    )
    if not modules or len(modules) != len(module_ids):
        delivery_error("delivery_module_required")
    return modules


def require_delivery_leads(modules, actor):
    for module in modules:
        if module.lead_id is None or module.lead_id != getattr(actor, "pk", None):
            name = (module.lead.display_name or module.lead.username) if module.lead else "未设置负责人"
            delivery_error("delivery_module_lead_required", lead=name)


def prepare_intake_delivery(issue_data, project_id, actor):
    uuid_list = serializers.ListField(child=serializers.UUIDField())
    labels = uuid_list.run_validation(issue_data.get("labels", issue_data.get("label_ids", [])))
    validate_delivery_labels(labels, project_id)
    modules = delivery_modules(project_id, uuid_list.run_validation(issue_data.get("module_ids", [])))
    require_delivery_leads(modules, actor)
    return labels[0], [module.id for module in modules]


def save_intake_delivery(issue, label_id, module_ids):
    IssueLabel.objects.create(
        issue=issue, label_id=label_id, project_id=issue.project_id, workspace_id=issue.workspace_id
    )
    save_delivery_modules(issue, module_ids)


def protect_delivery_label(label, new_name=None):
    if new_name is not None and not isinstance(new_name, str):
        return
    if (
        label.name in TYPE_LABELS
        and new_name not in TYPE_LABELS
        and IssueLabel.objects.filter(label=label, issue__deleted_at__isnull=True).exists()
    ):
        delivery_error("delivery_label_required")


class DeliveryIssueMixin:
    """Validate and persist module links in the same transaction as the work item."""

    def get_fields(self):
        fields = super().get_fields()
        fields["module_ids"] = serializers.ListField(
            child=serializers.UUIDField(), required=False, allow_null=True, write_only=True
        )
        return fields

    def validate_acceptance(self, data, assignee_field, issue=None):
        issue = issue if issue is not None else self.instance
        project_id = issue.project_id if issue is not None else self.context["project_id"]
        request = self.context.get("request")
        actor = request.user if request else get_current_user()
        validate_issue_acceptance(data, issue, project_id, actor, assignee_field=assignee_field)

    def validate_delivery(self, data, label_field):
        project_id = self.instance.project_id if self.instance else self.context["project_id"]
        creating = self.instance is None
        if creating or label_field in data:
            validate_delivery_labels((getattr(label, "pk", label) for label in data.get(label_field, [])), project_id)
        parent = data.get("parent")
        parent_modules = None
        if creating and parent:
            parent_modules = delivery_modules(
                project_id,
                ModuleIssue.objects.filter(issue=parent, project_id=project_id).values_list("module_id", flat=True),
            )
        if creating or "module_ids" in data:
            ids = data.get("module_ids")
            if ids is None and parent_modules:
                ids = [module.id for module in parent_modules]
            modules = delivery_modules(project_id, ids)
            if creating:
                request = self.context.get("request")
                actor = request.user if request else get_current_user()
                require_delivery_leads(parent_modules or modules, actor)
            data["module_ids"] = [module.id for module in modules]


def save_delivery_modules(issue, module_ids):
    if module_ids is None:
        return
    links = ModuleIssue.objects.filter(issue=issue)
    links.exclude(module_id__in=module_ids).delete()
    existing = set(links.values_list("module_id", flat=True))
    ModuleIssue.objects.bulk_create(
        [
            ModuleIssue(issue=issue, module_id=module_id, project_id=issue.project_id, workspace_id=issue.workspace_id)
            for module_id in module_ids
            if module_id not in existing
        ],
        ignore_conflicts=True,
    )


def protect_delivery_module_removal(issue_id, module_ids):
    Issue.objects.select_for_update().filter(pk=issue_id).first()
    if not ModuleIssue.objects.filter(issue_id=issue_id).exclude(module_id__in=module_ids).exists():
        delivery_error("delivery_module_required")


def protect_delivery_module_deletion(module_id):
    issue_ids = ModuleIssue.objects.filter(module_id=module_id, issue__deleted_at__isnull=True)
    for issue_id in issue_ids.order_by("issue_id").values_list("issue_id", flat=True):
        protect_delivery_module_removal(issue_id, [module_id])


G_CHOCO_QUANT = "g-choco-quant"
MESSAGES["self_acceptance_forbidden"] = "Accepted 要由接收方确认，负责人不能自己验收。"
STATE_CONFIGURATION_MESSAGE = "状态全公司共用一套，只有工作区管理员能改。"


def validate_issue_acceptance(data, issue, project_id, actor, *, assignee_field="assignees"):
    if issue is not None and "state" not in data:
        return
    if not Project.objects.filter(pk=project_id, workspace__slug=G_CHOCO_QUANT).exists():
        return
    state = data.get("state")
    if state is None:
        states = State.objects.filter(project_id=project_id, is_triage=False)
        state = states.filter(default=True).first() or states.first()
    if state is None or state.name.strip().casefold() != "accepted" or (issue and issue.state_id == state.id):
        return

    actor_id = getattr(actor, "pk", None)
    # Reassigning and accepting in a single write must not bypass the rule.
    proposed = {getattr(member, "pk", member) for member in data.get(assignee_field, ())}
    if actor_id in proposed or (
        issue is not None and IssueAssignee.objects.filter(issue=issue, assignee_id=actor_id).exists()
    ):
        delivery_error("self_acceptance_forbidden")


def require_workspace_state_admin(request, slug, project_id, state_id=None):
    if slug != G_CHOCO_QUANT or request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return
    if request.method in {"PUT", "PATCH"}:
        if "name" not in request.data:
            return
        old_name = (
            State.objects.filter(pk=state_id, project_id=project_id, workspace__slug=slug)
            .values_list("name", flat=True)
            .first()
        )
        if old_name is None or old_name == request.data["name"]:
            return
    if not WorkspaceMember.objects.filter(workspace__slug=slug, member=request.user, role=20, is_active=True).exists():
        raise PermissionDenied(
            {
                "error": STATE_CONFIGURATION_MESSAGE,
                "issue_requirements": ["workspace_state_admin_required"],
            }
        )


def protect_project_state_configuration(view):
    @wraps(view)
    def wrapped(self, request, slug, project_id, pk=None):
        require_workspace_state_admin(request, slug, project_id, pk)
        if pk is None:
            return view(self, request, slug=slug, project_id=project_id)
        return view(self, request, slug=slug, project_id=project_id, pk=pk)

    return wrapped
