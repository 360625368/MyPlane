# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only

import uuid
from unittest.mock import Mock

import pytest
import requests
from django.core.cache import cache

from plane.db.models import WeComIntegration, WeComMemberBinding, User, Workspace, WorkspaceMember
from plane.license.utils.encryption import decrypt_data
from plane.utils.wecom import WeComError, access_token, send_member_message


def member(workspace, role=15, bot=False):
    unique = uuid.uuid4().hex
    user = User.objects.create(email=f"{unique}@example.com", username=unique, is_bot=bot)
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=role, is_active=True)
    return user


@pytest.fixture
def setup(api_client, workspace, create_user):
    api_client.force_authenticate(create_user)
    cache.clear()
    return api_client, workspace, create_user, f"/api/workspaces/{workspace.slug}/wecom/"


def save(client, url, secret="app-secret", **extra):
    data = {"corp_id": "corp", "agent_id": "1000001", "corp_secret": secret, "enabled": True}
    return client.put(url, {**data, **extra}, format="json")


@pytest.mark.contract
@pytest.mark.django_db
def test_config_is_admin_only_and_secret_is_encrypted_and_never_returned(setup):
    client, workspace, admin, url = setup
    assert save(client, url).status_code == 200
    config = WeComIntegration.objects.get(workspace=workspace)
    assert config.secret_encrypted != "app-secret"
    assert decrypt_data(config.secret_encrypted) == "app-secret"
    assert "app-secret" not in str(client.get(url).data)
    assert "secret_encrypted" not in str(client.get(url).data)
    assert save(client, url, secret="").status_code == 200
    assert save(client, url, secret="", corp_id="changed").status_code == 400
    config.refresh_from_db()
    assert config.corp_id == "corp"
    ordinary = member(workspace)
    client.force_authenticate(ordinary)
    for response in (
        client.get(url),
        save(client, url),
        client.patch(url, {"member_id": str(admin.id), "wecom_user_id": "id"}, format="json"),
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
        return client.patch(url, {"member_id": str(user.id), "wecom_user_id": uid}, format="json")

    assert bind(one, "ding-user").status_code == 204
    assert bind(two, "ding-user").status_code == 400
    assert bind(bot, "bot").status_code == 400
    assert bind(outsider, "outside").status_code == 400
    assert str(bot.id) not in {row["id"] for row in client.get(url).data["members"]}
    assert bind(one, "").status_code == 204
    assert not WeComMemberBinding.objects.filter(member=one).exists()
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
    monkeypatch.setattr("plane.app.views.workspace.wecom.access_token", check)
    monkeypatch.setattr("plane.app.views.workspace.wecom.send_member_message", send)
    assert client.post(url + "messages/", {"action": "check"}, format="json").status_code == 200
    send.assert_not_called()
    payload = {"action": "send", "member_id": str(user.id), "content": "Hello"}
    assert client.post(url + "messages/", payload, format="json").status_code == 400
    client.patch(url, {"member_id": str(user.id), "wecom_user_id": "staff"}, format="json")
    result = client.post(url + "messages/", payload, format="json")
    assert result.status_code == 200
    config, binding, content = send.call_args.args
    assert config.workspace_id == workspace.id and binding.member_id == user.id and content == "Hello"
    other = Workspace.objects.create(name="Other", slug="other-wecom", owner=admin)
    WorkspaceMember.objects.create(workspace=other, member=admin, role=20, is_active=True)
    assert client.get(f"/api/workspaces/{other.slug}/wecom/").data["config"]["has_secret"] is False


@pytest.mark.contract
@pytest.mark.django_db
def test_provider_payload_token_cache_and_timeout_redaction(setup, monkeypatch):
    client, workspace, _, url = setup
    save(client, url)
    user = member(workspace)
    config = WeComIntegration.objects.get(workspace=workspace)
    binding = WeComMemberBinding.objects.create(integration=config, member=user, wecom_user_id="staff")
    token_response = Mock(status_code=200)
    token_response.json.return_value = {"errcode": 0, "access_token": "token", "expires_in": 7200}
    message_response = Mock(status_code=200)
    message_response.json.return_value = {"errcode": 0, "msgid": "query"}
    get = Mock(return_value=token_response)
    monkeypatch.setattr("plane.utils.wecom.requests.get", get)
    post = Mock(return_value=message_response)
    monkeypatch.setattr("plane.utils.wecom.requests.post", post)
    assert send_member_message(config, binding, "你好") == "query"
    assert send_member_message(config, binding, "again") == "query"
    assert post.call_count == 2
    assert get.call_count == 1
    args = post.call_args_list[0].kwargs
    assert args["params"] == {"access_token": "token"}
    assert args["json"] == {
        "touser": "staff",
        "msgtype": "text",
        "agentid": 1000001,
        "text": {"content": "你好"},
        "safe": 0,
    }
    config.enabled = False
    with pytest.raises(WeComError, match="disabled"):
        send_member_message(config, binding, "never")
    config.enabled = True
    post.side_effect = requests.Timeout("sensitive-secret")
    with pytest.raises(WeComError, match="^wecom_unavailable$"):
        send_member_message(config, binding, "hello")
    assert post.call_count == 3
    post.side_effect = None
    post.return_value = message_response
    send_member_message(config, binding, "**任务更新**", message_type="markdown")
    assert post.call_args.kwargs["json"]["msgtype"] == "markdown"
    assert post.call_args.kwargs["json"]["markdown"] == {"content": "**任务更新**"}
    assert "text" not in post.call_args.kwargs["json"]


@pytest.mark.contract
@pytest.mark.django_db
def test_provider_rejections_do_not_report_success(setup, monkeypatch):
    client, workspace, _, url = setup
    save(client, url)
    config = WeComIntegration.objects.get(workspace=workspace)
    response = Mock(status_code=401)
    response.json.return_value = {"message": "secret"}
    post = Mock(return_value=response)
    monkeypatch.setattr("plane.utils.wecom.requests.get", post)
    with pytest.raises(WeComError, match="^wecom_rejected$"):
        access_token(config, refresh=True)


@pytest.mark.contract
@pytest.mark.django_db
def test_work_item_events_are_opt_in_and_saved_independently(setup):
    client, workspace, _, url = setup
    result = save(client, url)
    for field in ("notify_created", "notify_updated", "notify_deleted", "notify_comment"):
        assert result.data[field] is False
    assert save(client, url, notify_created=True, notify_deleted=True).status_code == 200
    config = WeComIntegration.objects.get(workspace=workspace)
    assert config.notify_created and config.notify_deleted and not config.notify_updated
    assert save(client, url, notify_created=False).data["notify_deleted"] is True
    assert save(client, url, notify_updated="invalid").status_code == 400


@pytest.mark.contract
@pytest.mark.django_db
def test_work_item_notification_recipients_content_and_deleted_assignees(setup, mocker, settings):
    from django.utils import timezone
    from datetime import timedelta
    from plane.db.models import Project, ProjectMember, State, Issue, IssueAssignee
    from plane.bgtasks.wecom_notifications import queue_work_item_notification, deliver_work_item_notification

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
    config = WeComIntegration.objects.get(workspace=workspace)
    for user in (one, two):
        WeComMemberBinding.objects.create(integration=config, member=user, wecom_user_id=str(user.id))
    IssueAssignee.objects.filter(issue=issue, assignee=former).update(deleted_at=timezone.now() - timedelta(days=1))
    queued = mocker.patch("plane.bgtasks.wecom_notifications.deliver_work_item_notification.delay")
    settings.APP_BASE_URL = "https://plane.example.com"
    queue_work_item_notification("issue.activity.created", issue.id, project.id, admin.id, [])
    args = queued.call_args.args
    assert set(args[3]) == {str(one.id), str(two.id)}
    assert "Fix login" in args[4] and "Login fails" in args[4] and "Todo" in args[4]
    assert "https://plane.example.com/" in args[4] and "<p>" not in args[4]
    Issue.objects.filter(pk=issue.id).update(description_html="<p>" + "长摘要" * 1000 + "</p>")
    queue_work_item_notification("issue.activity.updated", issue.id, project.id, admin.id, ["priority"])
    formatted = queued.call_args.args[4]
    assert len(formatted.encode("utf-8")) <= 2048
    assert "**内容摘要**" in formatted and "[查看 Work item 详情](https://plane.example.com/" in formatted
    assert formatted.endswith(f"/issues/{issue.id})")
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
    assert "优先级" in queued.call_args.args[4]
    one.display_name = "Editor A"
    one.save()
    for event in ("issue.activity.created", "issue.activity.updated"):
        queued.reset_mock()
        queue_work_item_notification(event, issue.id, project.id, one.id, ["priority"])
        event_args = queued.call_args.args
        assert event_args[3] == [str(two.id)]
        assert event_args[4].startswith("### Work item ")
        assert "触发人：Editor A" in event_args[4]
        assert event_args[5] == str(one.id)
    sending_guard = mocker.patch("plane.bgtasks.wecom_notifications.send_member_message")
    deliver_work_item_notification(
        str(workspace.id), str(project.id), "issue.activity.updated", [str(one.id), str(two.id)], "changed", str(one.id)
    )
    assert sending_guard.call_count == 1
    assert sending_guard.call_args.kwargs == {"message_type": "markdown"}
    assert sending_guard.call_args.args[1].member_id == two.id
    queued.reset_mock()
    queue_work_item_notification("issue.activity.updated", issue.id, project.id, two.id, ["priority"])
    assert queued.call_args.args[3] == [str(one.id)]
    IssueAssignee.objects.filter(issue=issue, assignee=two).update(deleted_at=timezone.now())
    queued.reset_mock()
    queue_work_item_notification("issue.activity.updated", issue.id, project.id, one.id, ["priority"])
    queued.assert_not_called()
    IssueAssignee.all_objects.filter(issue=issue, assignee=two).update(deleted_at=None)
    queued.reset_mock()
    Issue.all_objects.filter(pk=issue.id).update(deleted_at=timezone.now())
    IssueAssignee.objects.filter(issue=issue).update(deleted_at=timezone.now())
    queue_work_item_notification("issue.activity.deleted", issue.id, project.id, one.id, [])
    assert queued.call_args.args[3] == [str(two.id)]
    assert "Editor A" in queued.call_args.args[4]
    queued.reset_mock()
    queue_work_item_notification("issue.activity.deleted", issue.id, project.id, admin.id, [])
    args = queued.call_args.args
    assert set(args[3]) == {str(one.id), str(two.id)}
    assert "已删除" in args[4] and "https://" not in args[4]
    sending = mocker.patch("plane.bgtasks.wecom_notifications.send_member_message")
    sending.side_effect = [WeComError("wecom_unavailable"), None]
    mocker.patch("plane.bgtasks.wecom_notifications.log_exception")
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


@pytest.mark.contract
@pytest.mark.django_db
def test_wecom_recipient_byte_limit_and_provider_errors(setup, mocker):
    client, workspace, admin, url = setup
    save(client, url)
    config = WeComIntegration.objects.get(workspace=workspace)
    binding = WeComMemberBinding.objects.create(integration=config, member=admin, wecom_user_id="member")
    mocker.patch("plane.utils.wecom.access_token", return_value="token")
    post = mocker.patch("plane.utils.wecom.requests.post")
    with pytest.raises(WeComError, match="wecom_message_too_long"):
        send_member_message(config, binding, "中" * 683)
    post.assert_not_called()
    for invalid in ("@all", "one|two"):
        binding.wecom_user_id = invalid
        with pytest.raises(WeComError, match="wecom_recipient_rejected"):
            send_member_message(config, binding, "hello")
    post.assert_not_called()
    binding.wecom_user_id = "member"
    post.return_value = Mock(status_code=200)
    for payload, code in (
        ({"errcode": 0, "invaliduser": "member", "msgid": "id"}, "wecom_recipient_rejected"),
        ({"errcode": 45009}, "wecom_rate_limited"),
        ({"errcode": 60020}, "wecom_ip_not_allowed"),
        ({"errcode": 40014}, "wecom_rejected"),
    ):
        post.return_value.json.return_value = payload
        with pytest.raises(WeComError, match=code):
            send_member_message(config, binding, "hello")


@pytest.mark.contract
@pytest.mark.django_db
def test_provider_migration_clears_old_credentials_and_bindings(setup):
    from importlib import import_module
    from django.apps import apps

    client, workspace, admin, url = setup
    save(client, url, notify_created=True)
    config = WeComIntegration.objects.get(workspace=workspace)
    WeComMemberBinding.objects.create(integration=config, member=admin, wecom_user_id="old-provider-user")
    import_module("plane.db.migrations.0133_wecom_integration").reset_provider(apps, None)
    config.refresh_from_db()
    assert not config.enabled and not config.secret_encrypted and not config.corp_id and not config.agent_id
    assert config.notify_created
    assert not WeComMemberBinding.objects.exists()


@pytest.mark.contract
@pytest.mark.django_db
def test_comment_mentions_notify_only_new_recipients(setup, mocker):
    import json

    from plane.bgtasks.issue_activities_task import issue_activity
    from plane.bgtasks.wecom_notifications import deliver_work_item_notification
    from plane.db.models import Issue, IssueAssignee, IssueComment, Project, ProjectMember

    client, workspace, actor, url = setup
    save(client, url)
    project = Project.objects.create(workspace=workspace, name="Test", identifier="TEST")
    issue = Issue.objects.create(project=project, workspace=workspace, name="Task")
    comment = IssueComment.objects.create(issue=issue, project=project, workspace=workspace, actor=actor)
    first, second, assignee = member(workspace), member(workspace), member(workspace)
    config = WeComIntegration.objects.get(workspace=workspace)
    for user in (actor, first, second, assignee):
        ProjectMember.objects.create(project=project, workspace=workspace, member=user, role=15)
        WeComMemberBinding.objects.create(integration=config, member=user, wecom_user_id=str(user.id))
    IssueAssignee.objects.create(project=project, workspace=workspace, issue=issue, assignee=assignee)
    queued = mocker.patch.object(deliver_work_item_notification, "delay")
    send = mocker.patch("plane.bgtasks.wecom_notifications.send_member_message")

    def post(users, old=None):
        html = "请确认" + "".join(
            f'<mention-component entity_name="user_mention" entity_identifier="{user.id}"></mention-component>'
            for user in users
        )
        data = json.dumps({"id": str(comment.id), "comment_html": html})
        issue_activity(
            type="comment.activity.created" if old is None else "comment.activity.updated",
            requested_data=data, current_instance=old, issue_id=str(issue.id), project_id=str(project.id),
            actor_id=str(actor.id), epoch=1, notification=False,
        )
        return data

    post([first])
    queued.assert_not_called()
    assert save(client, url, notify_comment=True).data["notify_comment"] is True
    old = post([actor, first, first])
    queued.assert_called_once()
    args = queued.call_args.args
    assert args[3] == [str(first.id)]
    assert "请确认" in args[4] and "评论内容" in args[4]
    deliver_work_item_notification(*args)
    send.assert_called_once()
    assert send.call_args.args[1].member_id == first.id
    queued.reset_mock()
    post([first], old)
    queued.assert_not_called()
    post([first, second], old)
    queued.assert_called_once()
    assert queued.call_args.args[3] == [str(second.id)]
