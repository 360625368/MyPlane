# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only

import uuid
from unittest.mock import Mock

import pytest
import requests
from django.core.cache import cache

from plane.db.models import DingTalkIntegration, DingTalkMemberBinding, User, Workspace, WorkspaceMember
from plane.license.utils.encryption import decrypt_data
from plane.utils.dingtalk import DingTalkError, access_token, send_member_message


def member(workspace, role=15, bot=False):
    unique = uuid.uuid4().hex
    user = User.objects.create(email=f"{unique}@example.com", username=unique, is_bot=bot)
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=role, is_active=True)
    return user


@pytest.fixture
def setup(api_client, workspace, create_user):
    api_client.force_authenticate(create_user)
    cache.clear()
    return api_client, workspace, create_user, f"/api/workspaces/{workspace.slug}/dingtalk/"


def save(client, url, secret="app-secret", **extra):
    data = {"corp_id": "corp", "app_key": "key", "robot_code": "robot", "app_secret": secret, "enabled": True}
    return client.put(url, {**data, **extra}, format="json")


@pytest.mark.contract
@pytest.mark.django_db
def test_config_is_admin_only_and_secret_is_encrypted_and_never_returned(setup):
    client, workspace, admin, url = setup
    assert save(client, url).status_code == 200
    config = DingTalkIntegration.objects.get(workspace=workspace)
    assert config.secret_encrypted != "app-secret"
    assert decrypt_data(config.secret_encrypted) == "app-secret"
    assert "app-secret" not in str(client.get(url).data)
    assert "secret_encrypted" not in str(client.get(url).data)
    assert save(client, url, secret="").status_code == 200
    assert save(client, url, secret="", app_key="changed").status_code == 400
    config.refresh_from_db()
    assert config.app_key == "key"
    ordinary = member(workspace)
    client.force_authenticate(ordinary)
    for response in (
        client.get(url),
        save(client, url),
        client.patch(url, {"member_id": str(admin.id), "dingtalk_user_id": "id"}, format="json"),
        client.post(url + "messages/", {"action": "check"}, format="json"),
    ):
        assert response.status_code == 403


@pytest.mark.contract
@pytest.mark.django_db
def test_member_binding_scope_uniqueness_and_unbind(setup):
    client, workspace, admin, url = setup
    one, two = member(workspace), member(workspace)
    bot = member(workspace, bot=True)
    outsider = User.objects.create(email="outside@example.com", username="outside")
    assert save(client, url).status_code == 200

    def bind(user, uid):
        return client.patch(url, {"member_id": str(user.id), "dingtalk_user_id": uid}, format="json")

    assert bind(one, "ding-user").status_code == 204
    assert bind(two, "ding-user").status_code == 400
    assert bind(bot, "bot").status_code == 400
    assert bind(outsider, "outside").status_code == 400
    assert str(bot.id) not in {row["id"] for row in client.get(url).data["members"]}
    assert bind(one, "").status_code == 204
    assert not DingTalkMemberBinding.objects.filter(member=one).exists()
    assert bind(two, "ding-user").status_code == 204
    WorkspaceMember.objects.filter(workspace=workspace, member=two).update(is_active=False)
    assert str(two.id) not in {row["id"] for row in client.get(url).data["members"]}
    assert (
        client.post(
            url + "messages/", {"action": "send", "member_id": str(two.id), "content": "hello"}, format="json"
        ).status_code
        == 400
    )


@pytest.mark.contract
@pytest.mark.django_db
def test_check_and_send_require_binding_and_use_saved_config(setup, monkeypatch):
    client, workspace, admin, url = setup
    user = member(workspace)
    save(client, url)
    check = Mock(return_value="access-token")
    send = Mock(return_value="query")
    monkeypatch.setattr("plane.app.views.workspace.dingtalk.access_token", check)
    monkeypatch.setattr("plane.app.views.workspace.dingtalk.send_member_message", send)
    assert client.post(url + "messages/", {"action": "check"}, format="json").status_code == 200
    send.assert_not_called()
    payload = {"action": "send", "member_id": str(user.id), "content": "Hello"}
    assert client.post(url + "messages/", payload, format="json").status_code == 400
    client.patch(url, {"member_id": str(user.id), "dingtalk_user_id": "staff"}, format="json")
    result = client.post(url + "messages/", payload, format="json")
    assert result.status_code == 200
    config, binding, content = send.call_args.args
    assert config.workspace_id == workspace.id and binding.member_id == user.id and content == "Hello"
    other = Workspace.objects.create(name="Other", slug="other-dingtalk", owner=admin)
    WorkspaceMember.objects.create(workspace=other, member=admin, role=20, is_active=True)
    assert client.get(f"/api/workspaces/{other.slug}/dingtalk/").data["config"]["has_secret"] is False


@pytest.mark.contract
@pytest.mark.django_db
def test_provider_payload_token_cache_and_timeout_redaction(setup, monkeypatch):
    client, workspace, _, url = setup
    save(client, url)
    user = member(workspace)
    config = DingTalkIntegration.objects.get(workspace=workspace)
    binding = DingTalkMemberBinding.objects.create(integration=config, member=user, dingtalk_user_id="staff")
    token_response = Mock(status_code=200)
    token_response.json.return_value = {"accessToken": "token", "expireIn": 7200}
    message_response = Mock(status_code=200)
    message_response.json.return_value = {"processQueryKey": "query"}
    post = Mock(side_effect=[token_response, message_response, message_response])
    monkeypatch.setattr("plane.utils.dingtalk.requests.post", post)
    assert send_member_message(config, binding, "你好") == "query"
    assert send_member_message(config, binding, "again") == "query"
    assert post.call_count == 3
    args = post.call_args_list[1].kwargs
    assert args["headers"]["x-acs-dingtalk-access-token"] == "token"
    assert args["json"]["userIds"] == ["staff"] and args["json"]["robotCode"] == "robot"
    assert args["json"]["msgKey"] == "sampleText"
    config.enabled = False
    with pytest.raises(DingTalkError, match="disabled"):
        send_member_message(config, binding, "never")
    config.enabled = True
    post.side_effect = requests.Timeout("sensitive-secret")
    with pytest.raises(DingTalkError, match="^dingtalk_unavailable$"):
        send_member_message(config, binding, "hello")
    assert post.call_count == 4


@pytest.mark.contract
@pytest.mark.django_db
def test_provider_rejections_do_not_report_success(setup, monkeypatch):
    client, workspace, _, url = setup
    save(client, url)
    config = DingTalkIntegration.objects.get(workspace=workspace)
    response = Mock(status_code=401)
    response.json.return_value = {"message": "secret"}
    post = Mock(return_value=response)
    monkeypatch.setattr("plane.utils.dingtalk.requests.post", post)
    with pytest.raises(DingTalkError, match="^dingtalk_rejected$"):
        access_token(config, refresh=True)


@pytest.mark.contract
@pytest.mark.django_db
def test_work_item_events_are_opt_in_and_saved_independently(setup):
    client, workspace, _, url = setup
    result = save(client, url)
    for field in ("notify_created", "notify_updated", "notify_deleted"):
        assert result.data[field] is False
    assert save(client, url, notify_created=True, notify_deleted=True).status_code == 200
    config = DingTalkIntegration.objects.get(workspace=workspace)
    assert config.notify_created and config.notify_deleted and not config.notify_updated
    assert save(client, url, notify_created=False).data["notify_deleted"] is True
    assert save(client, url, notify_updated="invalid").status_code == 400


@pytest.mark.contract
@pytest.mark.django_db
def test_work_item_notification_recipients_content_and_deleted_assignees(setup, mocker, settings):
    from django.utils import timezone
    from datetime import timedelta
    from plane.db.models import Project, ProjectMember, State, Issue, IssueAssignee
    from plane.bgtasks.dingtalk_notifications import queue_work_item_notification, deliver_work_item_notification

    client, workspace, admin, url = setup
    save(client, url, notify_created=True, notify_updated=True, notify_deleted=True)
    project = Project.objects.create(workspace=workspace, name="Test project", identifier="TEST")
    state = State.objects.create(workspace=workspace, project=project, name="Todo", group="unstarted")
    issue = Issue.objects.create(
        workspace=workspace,
        project=project,
        state=state,
        name="Fix login",
        description_html="<p>Login fails</p>",
        priority="high",
    )
    one, two, former = member(workspace), member(workspace), member(workspace)
    for user in (one, two, former):
        ProjectMember.objects.create(project=project, workspace=workspace, member=user, role=15)
        IssueAssignee.objects.create(project=project, workspace=workspace, issue=issue, assignee=user)
    config = DingTalkIntegration.objects.get(workspace=workspace)
    for user in (one, two):
        DingTalkMemberBinding.objects.create(integration=config, member=user, dingtalk_user_id=str(user.id))
    IssueAssignee.objects.filter(issue=issue, assignee=former).update(deleted_at=timezone.now() - timedelta(days=1))
    queued = mocker.patch("plane.bgtasks.dingtalk_notifications.deliver_work_item_notification.delay")
    settings.APP_BASE_URL = "https://plane.example.com"
    queue_work_item_notification("issue.activity.created", issue.id, project.id, admin.id, [])
    args = queued.call_args.args
    assert set(args[3]) == {str(one.id), str(two.id)}
    assert "Fix login" in args[4] and "Login fails" in args[4] and "Todo" in args[4]
    assert "https://plane.example.com/" in args[4] and "<p>" not in args[4]
    from plane.bgtasks.issue_activities_task import issue_activity
    import json

    queued.reset_mock()
    issue_activity(
        type="issue.activity.created",
        requested_data=json.dumps({"assignee_ids": []}),
        current_instance=None,
        issue_id=str(issue.id),
        project_id=str(project.id),
        actor_id=str(admin.id),
        epoch=1,
        notification=False,
    )
    assert queued.call_count == 1
    queued.reset_mock()
    queue_work_item_notification("issue.activity.updated", issue.id, project.id, admin.id, [])
    queued.assert_not_called()
    queue_work_item_notification("issue.activity.updated", issue.id, project.id, admin.id, ["priority"])
    assert "priority" in queued.call_args.args[4]
    queued.reset_mock()
    Issue.all_objects.filter(pk=issue.id).update(deleted_at=timezone.now())
    IssueAssignee.objects.filter(issue=issue).update(deleted_at=timezone.now())
    queue_work_item_notification("issue.activity.deleted", issue.id, project.id, admin.id, [])
    args = queued.call_args.args
    assert set(args[3]) == {str(one.id), str(two.id)}
    assert "已删除" in args[4] and "https://" not in args[4]
    sending = mocker.patch("plane.bgtasks.dingtalk_notifications.send_member_message")
    sending.side_effect = [DingTalkError("dingtalk_unavailable"), None]
    mocker.patch("plane.bgtasks.dingtalk_notifications.log_exception")
    deliver_work_item_notification(*args)
    assert sending.call_count == 2
    sending.reset_mock()
    sending.side_effect = None
    WorkspaceMember.objects.filter(workspace=workspace, member=one).update(is_active=False)
    ProjectMember.objects.filter(project=project, member=two).update(is_active=False)
    deliver_work_item_notification(*args)
    sending.assert_not_called()
    config.notify_deleted = False
    config.save()
    deliver_work_item_notification(*args)
    sending.assert_not_called()
