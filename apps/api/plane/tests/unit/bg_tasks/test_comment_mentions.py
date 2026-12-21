import json

import pytest

from plane.bgtasks.notification_task import notifications
from plane.db.models import Issue, IssueSubscriber, Notification, Project, ProjectMember, State, User


@pytest.mark.unit
@pytest.mark.parametrize("bot_sender", [True, False])
@pytest.mark.parametrize("editing", [True, False])
def test_comment_mentions(db, workspace, create_user, bot_sender, editing):
    project = Project.objects.create(workspace=workspace, name="Mentions", identifier="MEN")
    state = State.objects.create(project=project, workspace=workspace, name="Open", group="started")
    issue = Issue.objects.create(project=project, workspace=workspace, name="Test", state=state)
    bot = User.objects.create(username="bot", email="bot@example.org", is_bot=True)
    actor, recipient = (bot, create_user) if bot_sender else (create_user, bot)
    other = User.objects.create(username="other", email="other@example.org", is_bot=True)
    for user in (actor, recipient, other):
        ProjectMember.objects.create(project=project, workspace=workspace, member=user)
    IssueSubscriber.objects.create(project=project, workspace=workspace, issue=issue, subscriber=other)
    old = f'<mention-component entity_name="user_mention" entity_identifier="{other.id}"></mention-component>'
    html = "".join(
        f'<mention-component entity_name="user_mention" entity_identifier="{user.id}"></mention-component>'
        for user in (actor, recipient, recipient)
    )
    activity = dict(
        comment="created a comment",
        field="comment",
        issue_comment=str(issue.id),
        issue_detail={"id": str(issue.id)},
        new_value=old + html,
        old_value=old if editing else "",
    )
    notifications(
        type="comment.activity.updated" if editing else "comment.activity.created",
        issue_id=str(issue.id),
        actor_id=str(actor.id),
        project_id=str(project.id),
        subscriber=False,
        issue_activities_created=json.dumps([activity]),
        requested_data="{}",
        current_instance=None,
    )
    mentions = Notification.objects.filter(sender="in_app:issue_activities:mentioned")
    expected = [recipient.id] if editing else [recipient.id, other.id]
    assert sorted(mentions.values_list("receiver_id", flat=True)) == sorted(expected)
