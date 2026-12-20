# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from uuid import uuid4

import pytest
from rest_framework.test import APIClient

from plane.db.models import APIToken, Issue, Project, ProjectMember, User, WorkspaceMember


@pytest.mark.contract
@pytest.mark.parametrize("token_api", [False, True], ids=["web", "rest-mcp"])
def test_issue_save_requirements_and_legacy_reads(workspace, create_user, token_api):
    project = Project.objects.create(name="Requirements", identifier="REQ", workspace=workspace, created_by=create_user)
    other = User.objects.create(username=uuid4().hex, email=f"{uuid4()}@example.test")
    WorkspaceMember.objects.create(workspace=workspace, member=other, role=15)
    for user in (create_user, other):
        ProjectMember.objects.create(project=project, workspace=workspace, member=user, role=20)
    client = APIClient()
    prefix, resource, assignee_key, parent_key = "/api", "issues", "assignee_ids", "parent_id"
    if token_api:
        token = APIToken.objects.create(user=create_user, token=uuid4().hex)
        client.credentials(HTTP_X_API_KEY=token.token)
        prefix, resource, assignee_key, parent_key = "/api/v1", "work-items", "assignees", "parent"
    else:
        client.force_authenticate(user=create_user)
    url = f"{prefix}/workspaces/{workspace.slug}/projects/{project.id}/{resource}/"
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

    parent = client.post(url, {"name": "Valid", assignee_key: [owner], "acceptance_criteria": criteria}, format="json")
    assert parent.status_code == 201, parent.data
    parent_url = url + f"{parent.data['id']}/"
    assert client.get(parent_url).data["acceptance_criteria"] == criteria
    assert client.patch(parent_url, {assignee_key: []}, format="json").status_code == 400

    child = client.post(url, {"name": "Child", parent_key: parent.data["id"], assignee_key: [owner]}, format="json")
    assert child.status_code == 201, child.data
    assert client.patch(url + f"{child.data['id']}/", {parent_key: None}, format="json").status_code == 400

    old = Issue.objects.create(project=project, workspace=workspace, name="Legacy")
    legacy_url = url + f"{old.id}/"
    opened = client.get(legacy_url)
    assert opened.status_code == 200, opened.data
    assert opened.data["acceptance_criteria"] == ""
    assert client.patch(legacy_url, {"name": "Legacy changed"}, format="json").status_code == 400
    assert client.patch(
        legacy_url, {assignee_key: [owner], "acceptance_criteria": criteria}, format="json"
    ).status_code in (200, 204)
