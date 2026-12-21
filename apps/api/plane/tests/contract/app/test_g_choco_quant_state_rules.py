# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from uuid import uuid4

import pytest
from rest_framework.test import APIClient

from plane.db.models import APIToken, Issue, IssueAssignee, Project, ProjectMember, State, User, WorkspaceMember
from plane.utils.issue_requirements import MESSAGES, STATE_CONFIGURATION_MESSAGE


@pytest.mark.contract
@pytest.mark.parametrize("token_api", [False, True], ids=["web", "rest-mcp"])
def test_g_choco_quant_workflow_permissions(workspace, create_user, token_api):
    workspace.slug = "g-choco-quant"
    workspace.save(update_fields=["slug"])
    owner = create_user
    lead = User.objects.create(username=uuid4().hex, email=f"{uuid4()}@example.test")
    receiver = User.objects.create(username=uuid4().hex, email=f"{uuid4()}@example.test")
    WorkspaceMember.objects.update_or_create(workspace=workspace, member=owner, defaults={"role": 20})
    WorkspaceMember.objects.create(workspace=workspace, member=lead, role=15)
    WorkspaceMember.objects.create(workspace=workspace, member=receiver, role=15)
    project = Project.objects.create(name="Workflow", identifier="WF", workspace=workspace, created_by=owner)
    ProjectMember.objects.create(project=project, workspace=workspace, member=lead, role=20)
    ProjectMember.objects.create(project=project, workspace=workspace, member=owner, role=15)
    ProjectMember.objects.create(project=project, workspace=workspace, member=receiver, role=15)

    def client_for(user):
        client = APIClient()
        if token_api:
            token = APIToken.objects.create(user=user, token=uuid4().hex)
            client.credentials(HTTP_X_API_KEY=token.token)
        else:
            client.force_authenticate(user=user)
        return client

    author = client_for(lead)
    reviewer = client_for(owner)
    root = f"{'/api/v1' if token_api else '/api'}/workspaces/{workspace.slug}/projects/{project.id}/"
    initial = State.objects.create(project=project, workspace=workspace, name="Built", group="started")
    accepted = State.objects.create(project=project, workspace=workspace, name="Accepted", group="completed")
    issue = Issue.objects.create(
        project=project,
        workspace=workspace,
        name="Test delivery",
        state=initial,
        acceptance_criteria="接收方能用交付物生成报表。",
    )
    IssueAssignee.objects.create(issue=issue, workspace=workspace, project=project, assignee=lead)
    url = f"{root}{'work-items' if token_api else 'issues'}/{issue.id}/"
    state_field, assignee_field = ("state", "assignees") if token_api else ("state_id", "assignee_ids")
    target = {state_field: str(accepted.id)}
    for changes in (target, {**target, assignee_field: [str(owner.id)]}):
        denied = author.patch(url, changes, format="json")
        assert denied.status_code == 400
        assert MESSAGES["self_acceptance_forbidden"] in str(denied.data["error"])
        issue.refresh_from_db()
        assert issue.state_id == initial.id
    # Even workspace admins cannot accept their own delivery.
    IssueAssignee.objects.filter(issue=issue).update(assignee=owner)
    denied = reviewer.patch(url, target, format="json")
    assert denied.status_code == 400
    assert str(denied.data["error"][0]) == "Accepted 要由接收方确认，负责人不能自己验收。"
    issue.refresh_from_db()
    assert issue.state_id == initial.id
    IssueAssignee.objects.filter(issue=issue).update(assignee=lead)
    member = client_for(receiver)
    assert member.patch(url, target, format="json").status_code in (200, 204)
    issue.refresh_from_db()
    assert issue.state_id == accepted.id
    assert author.patch(url, {"name": "Already accepted", **target}, format="json").status_code in (200, 204)

    states = root + "states/"
    state_url = states + f"{initial.id}/"
    for method, path, data in (
        ("post", states, {"name": "Test State", "group": "started", "color": "#123456"}),
        ("patch", state_url, {"name": "Changed"}),
        ("delete", state_url, None),
    ):
        for client in (author, member):
            response = getattr(client, method)(path, data, format="json")
            assert response.status_code == 403, response.data
            assert str(response.data["error"]) == STATE_CONFIGURATION_MESSAGE
    initial.refresh_from_db()
    assert initial.name == "Built"
    assert reviewer.patch(state_url, {"name": "Temporary name"}, format="json").status_code == 200
    assert reviewer.patch(state_url, {"name": "Built"}, format="json").status_code == 200
    created = reviewer.post(states, {"name": "Test State", "group": "started", "color": "#123456"}, format="json")
    assert created.status_code in (200, 201), created.data
    assert reviewer.delete(states + f"{created.data['id']}/").status_code == 204
    assert author.delete(url).status_code == 204
