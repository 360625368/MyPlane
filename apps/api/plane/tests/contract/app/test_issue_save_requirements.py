# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from uuid import uuid4

import pytest
from rest_framework.test import APIClient

from plane.db.models import APIToken, Issue, Label, Module, ModuleIssue, Project, ProjectMember, User, WorkspaceMember


@pytest.mark.contract
@pytest.mark.parametrize("token_api", [False, True], ids=["web", "rest-mcp"])
def test_issue_save_requirements_and_legacy_reads(workspace, create_user, token_api):
    project = Project.objects.create(name="Requirements", identifier="REQ", workspace=workspace, created_by=create_user)
    other = User.objects.create(username=uuid4().hex, email=f"{uuid4()}@example.test", display_name="模块负责人")
    WorkspaceMember.objects.create(workspace=workspace, member=other, role=15)
    for user in (create_user, other):
        ProjectMember.objects.create(project=project, workspace=workspace, member=user, role=20)
    module = Module.objects.create(project=project, workspace=workspace, name="Pipeline", lead=create_user)
    label = Label.objects.create(project=project, workspace=workspace, name="程序")
    extra = Label.objects.create(project=project, workspace=workspace, name="数据")
    client = APIClient()
    prefix, resource, assignee_key, parent_key = "/api", "issues", "assignee_ids", "parent_id"
    if token_api:
        token = APIToken.objects.create(user=create_user, token=uuid4().hex)
        client.credentials(HTTP_X_API_KEY=token.token)
        prefix, resource, assignee_key, parent_key = "/api/v1", "work-items", "assignees", "parent"
    else:
        client.force_authenticate(user=create_user)
    url = f"{prefix}/workspaces/{workspace.slug}/projects/{project.id}/{resource}/"
    label_key = "labels" if token_api else "label_ids"
    delivery = {label_key: [str(label.id)], "module_ids": [str(module.id)]}
    owner, second = str(create_user.id), str(other.id)
    criteria = "用户可以导出 CSV，文件包含全部可见行。"
    for assignees in ([], [owner, second]):
        result = client.post(
            url, {"name": "Invalid", assignee_key: assignees, "acceptance_criteria": criteria}, format="json"
        )
        assert result.status_code == 400, result.data
        assert result.data["issue_requirements"] == ["one_assignee_required"]
    for empty in ("", "   ", "TODO", "（待补充）", "……"):
        result = client.post(
            url, {"name": "Invalid", assignee_key: [owner], "acceptance_criteria": empty}, format="json"
        )
        assert result.status_code == 400, result.data
        assert result.data["issue_requirements"] == ["acceptance_criteria_required"]

    parent = client.post(
        url, {"name": "Valid", assignee_key: [owner], "acceptance_criteria": criteria, **delivery}, format="json"
    )
    assert parent.status_code == 201, parent.data
    parent_url = url + f"{parent.data['id']}/"
    assert client.get(parent_url).data["acceptance_criteria"] == criteria
    assert client.patch(parent_url, {assignee_key: []}, format="json").status_code == 400

    child = client.post(
        url,
        {"name": "Child", parent_key: parent.data["id"], assignee_key: [owner], label_key: [str(label.id)]},
        format="json",
    )
    assert child.status_code == 201, child.data
    assert client.patch(url + f"{child.data['id']}/", {parent_key: None}, format="json").status_code == 400

    assert ModuleIssue.objects.filter(issue_id=child.data["id"], module=module).exists()
    assert client.patch(parent_url, {label_key: []}, format="json").status_code == 400
    assert client.patch(parent_url, {"module_ids": []}, format="json").status_code == 400
    module_resource = "module-issues" if token_api else "issues"
    remove_url = (
        f"{prefix}/workspaces/{workspace.slug}/projects/{project.id}/modules/{module.id}/"
        f"{module_resource}/{parent.data['id']}/"
    )
    assert client.delete(remove_url).status_code == 400

    valid = {"name": "Delivery", assignee_key: [owner], "acceptance_criteria": criteria, **delivery}
    for data, code, message in (
        ({label_key: []}, "delivery_label_required", "请选一个类型标签"),
        ({label_key: [str(label.id), str(extra.id)]}, "delivery_label_multiple", "只能打一个类型标签"),
        ({"module_ids": []}, "delivery_module_required", "请把工作项挂到所属模块"),
    ):
        denied = client.post(url, {**valid, **data}, format="json")
        assert denied.status_code == 400, denied.data
        assert denied.data["issue_requirements"] == [code]
        assert message in str(denied.data["error"])

    other_module = Module.objects.create(project=project, workspace=workspace, name="Other", lead=other)
    denied = client.post(url, {**valid, "module_ids": [str(other_module.id)]}, format="json")
    assert denied.status_code == 400, denied.data
    assert denied.data["issue_requirements"] == ["delivery_module_lead_required"]
    assert other.display_name in str(denied.data["error"])
    unauthorized_child = {"name": "Child", parent_key: parent.data["id"], assignee_key: [owner], **delivery}
    Module.objects.filter(pk=module.id).update(lead=other)
    assert client.post(url, unauthorized_child, format="json").data["issue_requirements"] == [
        "delivery_module_lead_required"
    ]
    assert client.delete(url + f"{child.data['id']}/").status_code == 204
    assert client.delete(parent_url).status_code == 204

    old = Issue.objects.create(project=project, workspace=workspace, name="Legacy")
    legacy_url = url + f"{old.id}/"
    opened = client.get(legacy_url)
    assert opened.status_code == 200, opened.data
    assert opened.data["acceptance_criteria"] == ""
    assert client.patch(legacy_url, {"name": "Legacy changed"}, format="json").status_code == 400
    assert client.patch(
        legacy_url, {assignee_key: [owner], "acceptance_criteria": criteria}, format="json"
    ).status_code in (200, 204)
