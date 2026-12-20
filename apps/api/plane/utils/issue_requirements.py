# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import re
import unicodedata
from html import unescape

from django.utils.html import strip_tags

from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from plane.db.models import IssueAssignee, ProjectMember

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
