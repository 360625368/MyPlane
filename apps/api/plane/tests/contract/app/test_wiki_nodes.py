# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import uuid
from datetime import timedelta
from io import StringIO
import json

import pytest
from django.utils import timezone
from django.core.management import call_command
from rest_framework import status
from rest_framework.test import APIClient

from plane.app.views.wiki.base import ensure_wiki_root
from plane.db.models import APIToken, Notification, User, WikiNode, WikiNodePermission, WikiNodeVersion, WorkspaceMember
from plane.utils.wiki_access import EDITABLE, INVISIBLE, VISIBLE, resolve_access
from plane.utils.wiki_merge import same_wiki_html


def _node(is_root=False, owned_by_id=None, user_id="member", explicit=None):
    return {
        "is_root": is_root,
        "owned_by_id": owned_by_id,
        "user_id": user_id,
        "explicit": explicit,
    }


@pytest.mark.unit
class TestWikiAccess:
    def test_root_is_editable_for_a_member(self):
        assert resolve_access([_node(is_root=True)]) == EDITABLE

    def test_new_node_is_invisible_without_a_grant(self):
        chain = [_node(is_root=True), _node(owned_by_id="creator")]
        assert resolve_access(chain) == INVISIBLE

    def test_creator_can_edit_their_own_node(self):
        chain = [_node(is_root=True, user_id="creator"), _node(owned_by_id="creator", user_id="creator")]
        assert resolve_access(chain) == EDITABLE

    def test_explicit_grant_is_used(self):
        chain = [_node(is_root=True), _node(owned_by_id="creator", explicit=VISIBLE)]
        assert resolve_access(chain) == VISIBLE

    def test_child_inherits_the_nearest_parent_grant(self):
        chain = [
            _node(is_root=True),
            _node(owned_by_id="creator", explicit=EDITABLE),
            _node(owned_by_id="creator"),
        ]
        assert resolve_access(chain) == EDITABLE

    def test_child_grant_overrides_invisible_ancestor(self):
        chain = [
            _node(is_root=True),
            _node(owned_by_id="creator", explicit=INVISIBLE),
            _node(owned_by_id="creator", explicit=EDITABLE),
        ]
        assert resolve_access(chain) == EDITABLE

    def test_child_can_be_editable_under_visible_parent(self):
        chain = [
            _node(is_root=True),
            _node(owned_by_id="creator", explicit=VISIBLE),
            _node(owned_by_id="creator", explicit=EDITABLE),
        ]
        assert resolve_access(chain) == EDITABLE

    def test_editable_parent_can_be_narrowed(self):
        chain = [
            _node(is_root=True),
            _node(owned_by_id="creator", explicit=EDITABLE),
            _node(owned_by_id="creator", explicit=VISIBLE),
        ]
        assert resolve_access(chain) == VISIBLE


@pytest.fixture(autouse=True)
def mute_wiki_soft_delete_task(monkeypatch):
    monkeypatch.setattr("plane.db.mixins.soft_delete_related_objects.delay", lambda *args, **kwargs: None)


def _member(workspace, role):
    unique = uuid.uuid4().hex[:8]
    user = User.objects.create(email=f"{unique}@plane.so", username=f"wiki_{unique}")
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=role, is_active=True)
    return user


def _root_id(client, workspace):
    listing = client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/")
    assert listing.status_code == status.HTTP_200_OK
    return next(node["id"] for node in listing.data if node["is_root"])


@pytest.mark.contract
@pytest.mark.parametrize("token_api", [False, True], ids=["web", "token"])
@pytest.mark.parametrize("role", ["owner", "admin", "member", "guest"])
def test_only_workspace_owner_can_create_copy_or_move_to_wiki_root(workspace, token_api, role):
    user = workspace.owner if role == "owner" else _member(workspace, {"admin": 20, "member": 15, "guest": 5}[role])
    client = APIClient()
    if token_api:
        token = APIToken.objects.create(user=user, label="Wiki root test", token=uuid.uuid4().hex)
        client.credentials(HTTP_X_API_KEY=token.token)
    else:
        client.force_authenticate(user=user)

    prefix = "/api/v1" if token_api else "/api"
    url = f"{prefix}/workspaces/{workspace.slug}/wiki/nodes/"
    root = ensure_wiki_root(workspace)
    folder = WikiNode.objects.create(workspace=workspace, parent=root, owned_by=user, name="Folder", node_type="folder")
    document = WikiNode.objects.create(
        workspace=workspace, parent=folder, owned_by=user, name="Nested document", node_type="file"
    )
    top_level = WikiNode.objects.create(
        workspace=workspace, parent=root, owned_by=user, name="Top-level document", node_type="file"
    )
    is_owner = role == "owner"
    if role != "guest":
        assert client.get(f"{url}{root.id}/").data["can_create_child"] is is_owner
        assert client.get(f"{url}{top_level.id}/").data["can_duplicate"] is is_owner
        assert client.get(f"{url}{document.id}/").data["can_duplicate"] is True
        assert client.post(f"{url}{document.id}/duplicate/", {}, format="json").status_code == 201

    expected_create = 201 if is_owner else 403
    assert client.post(url, {"parent_id": root.id, "name": "New", "node_type": "file"}, format="json").status_code == (
        expected_create
    )
    assert client.post(f"{url}{top_level.id}/duplicate/", {}, format="json").status_code == expected_create
    assert (
        client.post(f"{url}{document.id}/duplicate/", {"parent_id": root.id}, format="json").status_code
        == expected_create
    )
    moved = client.patch(f"{url}{document.id}/", {"parent_id": root.id}, format="json")
    assert moved.status_code == (200 if is_owner else 403)
    document.refresh_from_db()
    assert document.parent_id == (root.id if is_owner else folder.id)


@pytest.mark.contract
class TestWikiNodes:
    def test_guest_cannot_open_wiki(self, api_client, workspace):
        guest = _member(workspace, 5)
        api_client.force_authenticate(user=guest)
        response = api_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/")
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_member_only_sees_nodes_they_are_allowed_to_view(self, session_client, workspace, create_user):
        other = _member(workspace, 15)
        created = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": _root_id(session_client, workspace), "name": "Private", "node_type": "folder"},
            format="json",
        )
        assert created.status_code == status.HTTP_201_CREATED
        folder_id = created.data["id"]

        session_client.force_authenticate(user=other)
        listing = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/")
        assert folder_id not in {node["id"] for node in listing.data}
        hidden = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{folder_id}/")
        assert hidden.status_code == status.HTTP_404_NOT_FOUND

        session_client.force_authenticate(user=create_user)
        granted = session_client.put(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{folder_id}/access/",
            {"member_id": str(other.id), "access": "visible"},
            format="json",
        )
        assert granted.status_code == status.HTTP_200_OK

        session_client.force_authenticate(user=other)
        visible = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{folder_id}/")
        assert visible.status_code == status.HTTP_200_OK
        assert visible.data["can_create_child"] is False

    def test_editable_member_can_create_a_child(self, session_client, workspace, create_user):
        WorkspaceMember.objects.filter(workspace=workspace, member=create_user).update(role=15)
        other = _member(workspace, 15)
        folder = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": _root_id(session_client, workspace), "name": "Shared", "node_type": "folder"},
            format="json",
        )
        session_client.put(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{folder.data['id']}/access/",
            {"member_id": str(other.id), "access": "editable"},
            format="json",
        )
        session_client.force_authenticate(user=other)
        child = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": folder.data["id"], "name": "Notes", "node_type": "file"},
            format="json",
        )
        assert child.status_code == status.HTTP_201_CREATED
        assert child.data["is_creator"] is True

        session_client.force_authenticate(user=create_user)
        visible = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{child.data['id']}/")
        assert visible.status_code == status.HTTP_200_OK
        assert visible.data["can_edit_body"] is True

    @pytest.mark.parametrize(
        ("parent_access", "child_access"),
        [("invisible", "editable"), ("visible", "editable"), ("editable", "invisible")],
    )
    @pytest.mark.parametrize("token_api", [False, True], ids=["web", "token"])
    def test_child_grants_override_parent_without_widening_siblings(
        self, session_client, workspace, create_user, parent_access, child_access, token_api
    ):
        other = _member(workspace, 15)
        owner = create_user
        base = f"/api/workspaces/{workspace.slug}/wiki/nodes/"
        parent = session_client.post(
            base,
            {"parent_id": _root_id(session_client, workspace), "name": "Parent", "node_type": "folder"},
            format="json",
        ).data
        nested = session_client.post(
            base, {"parent_id": parent["id"], "name": "Nested", "node_type": "folder"}, format="json"
        ).data
        WikiNode.objects.filter(id__in=[parent["id"], nested["id"]]).update(
            description_html="<p>Folder body</p>", description_json={"type": "doc"}, logo_props={"name": "private"}
        )
        children = [
            session_client.post(
                base, {"parent_id": nested["id"], "name": name, "node_type": "file"}, format="json"
            ).data
            for name in ["Shared", "Sibling"]
        ]
        assert (
            session_client.put(
                base + parent["id"] + "/access/", {"member_id": str(other.id), "access": parent_access}, format="json"
            ).status_code
            == status.HTTP_200_OK
        )
        child = children[0]
        assert (
            session_client.put(
                base + child["id"] + "/access/", {"member_id": str(other.id), "access": child_access}, format="json"
            ).status_code
            == status.HTTP_200_OK
        )

        reader = APIClient()
        read_base = base
        if token_api:
            token = APIToken.objects.create(user=other, label="Wiki access test", token=uuid.uuid4().hex)
            reader.credentials(HTTP_X_API_KEY=token.token)
            read_base = base.replace("/api/", "/api/v1/", 1)
        else:
            reader.force_authenticate(user=other)
        listing = reader.get(read_base)
        by_id = {node["id"]: node for node in listing.data}
        assert (child["id"] in by_id) == (child_access != "invisible")
        for folder in [parent, nested]:
            folder_url = read_base + folder["id"] + "/"
            detail = reader.get(folder_url)
            assert detail.status_code == 200
            assert detail.data["name"] == folder["name"]
            assert detail.data["navigation_only"] == (parent_access == "invisible")
            assert by_id[folder["id"]]["can_create_child"] == (parent_access == "editable")
            if parent_access == "invisible":
                assert "description_html" not in detail.data
                assert "description_json" not in detail.data
                assert detail.data["owned_by"] is None
                assert detail.data["logo_props"] == {}
                assert reader.patch(folder_url, {"name": "Denied"}, format="json").status_code == 404
                assert reader.delete(folder_url).status_code == 404
                assert reader.get(folder_url + "access/").status_code == 404
                assert reader.post(folder_url + "state/", {"archived": True}, format="json").status_code == 404
                assert (
                    reader.post(
                        read_base, {"parent_id": folder["id"], "name": "Denied", "node_type": "file"}, format="json"
                    ).status_code
                    == 404
                )
            else:
                assert detail.data["description_html"] == "<p>Folder body</p>"
        sibling_url = read_base + children[1]["id"] + "/"
        assert (children[1]["id"] in by_id) == (parent_access != "invisible")
        assert reader.get(sibling_url).status_code == (404 if parent_access == "invisible" else 200)
        if parent_access == "visible":
            assert reader.post(sibling_url + "changes/", {}, format="json").status_code == 403
        child_url = read_base + child["id"] + "/"
        detail = reader.get(child_url)
        assert detail.status_code == (200 if child_access == "editable" else 404)
        if child_access == "editable":
            assert detail.data["access"] == child_access
        assert reader.post(child_url + "changes/", {}, format="json").status_code == (
            201 if child_access == "editable" else 404
        )

        session_client.force_authenticate(user=owner)
        assert (
            session_client.put(
                base + child["id"] + "/access/", {"member_id": str(other.id), "access": None}, format="json"
            ).status_code
            == status.HTTP_200_OK
        )
        listing = {node["id"]: node for node in reader.get(read_base).data}
        assert (parent["id"] in listing) == (parent_access != "invisible")
        assert (child["id"] in listing) == (parent_access != "invisible")

    def test_only_the_creator_can_delete_or_change_access(self, session_client, workspace, create_user):
        other = _member(workspace, 15)
        created = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": _root_id(session_client, workspace), "name": "Notes", "node_type": "file"},
            format="json",
        ).data
        session_client.put(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{created['id']}/access/",
            {"member_id": str(other.id), "access": "editable"},
            format="json",
        )
        session_client.force_authenticate(user=other)
        assert (
            session_client.delete(f"/api/workspaces/{workspace.slug}/wiki/nodes/{created['id']}/").status_code
            == status.HTTP_403_FORBIDDEN
        )
        assert (
            session_client.put(
                f"/api/workspaces/{workspace.slug}/wiki/nodes/{created['id']}/access/",
                {"member_id": str(create_user.id), "access": "visible"},
                format="json",
            ).status_code
            == status.HTTP_403_FORBIDDEN
        )

    def test_creator_can_delete_a_folder_that_holds_another_creators_file(self, session_client, workspace, create_user):
        WorkspaceMember.objects.filter(workspace=workspace, member=create_user).update(role=15)
        other = _member(workspace, 15)
        parent = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": _root_id(session_client, workspace), "name": "Shared", "node_type": "folder"},
            format="json",
        )
        session_client.put(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{parent.data['id']}/access/",
            {"member_id": str(other.id), "access": "editable"},
            format="json",
        )
        session_client.force_authenticate(user=other)
        session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": parent.data["id"], "name": "Theirs", "node_type": "file"},
            format="json",
        )
        session_client.force_authenticate(user=create_user)
        response = session_client.delete(f"/api/workspaces/{workspace.slug}/wiki/nodes/{parent.data['id']}/")
        assert response.status_code == status.HTTP_204_NO_CONTENT

    def test_creator_can_move_rename_delete_and_restore(self, session_client, workspace):
        root_id = _root_id(session_client, workspace)
        destination = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": root_id, "name": "Destination", "node_type": "folder"},
            format="json",
        ).data
        node = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": root_id, "name": "Draft", "node_type": "file"},
            format="json",
        ).data
        renamed = session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node['id']}/",
            {"name": "Published", "parent_id": destination["id"], "sort_order": 10},
            format="json",
        )
        assert renamed.status_code == status.HTTP_200_OK
        assert renamed.data["name"] == "Published"
        assert renamed.data["parent_id"] == destination["id"]

        deleted = session_client.delete(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node['id']}/")
        assert deleted.status_code == status.HTTP_204_NO_CONTENT
        trash = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/trash/")
        assert node["id"] in {item["id"] for item in trash.data}

        restored = session_client.post(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node['id']}/restore/")
        assert restored.status_code == status.HTTP_200_OK
        assert restored.data["name"] == "Published"

    def test_permanent_delete_requires_trashed_nodes_and_removes_the_folder_tree(
        self, session_client, workspace, create_user
    ):
        WorkspaceMember.objects.filter(workspace=workspace, member=create_user).update(role=15)
        member = _member(workspace, 15)
        root = ensure_wiki_root(workspace)
        session_client.force_authenticate(user=member)
        folder = WikiNode.objects.create(
            workspace=workspace, parent=root, owned_by=member, name="Folder", node_type=WikiNode.FOLDER
        )
        child = WikiNode.objects.create(
            workspace=workspace, parent=folder, owned_by=member, name="Draft", node_type=WikiNode.FILE
        )
        url = f"/api/workspaces/{workspace.slug}/wiki/trash/{folder.id}/"
        assert session_client.delete(url).status_code == status.HTTP_403_FORBIDDEN
        WikiNode.objects.filter(id=folder.id).delete()
        assert session_client.delete(url).status_code == status.HTTP_403_FORBIDDEN

        session_client.force_authenticate(user=workspace.owner)
        assert session_client.delete(url).status_code == status.HTTP_409_CONFLICT
        WikiNode.objects.filter(id=child.id).delete()
        assert session_client.delete(url).status_code == status.HTTP_204_NO_CONTENT
        assert not WikiNode.all_objects.filter(id__in=[folder.id, child.id]).exists()
        restore_url = f"/api/workspaces/{workspace.slug}/wiki/nodes/{folder.id}/restore/"
        assert session_client.post(restore_url).status_code == status.HTTP_404_NOT_FOUND


def _age_latest_version(node_id):
    version = WikiNodeVersion.objects.filter(node_id=node_id).order_by("-last_saved_at").first()
    version.last_saved_at = timezone.now() - timedelta(seconds=700)
    version.save(update_fields=["last_saved_at"])
    return version


@pytest.mark.contract
class TestWikiDocument:
    def test_creator_publishes_immediately_and_can_restore_a_version(self, session_client, workspace, create_user):
        other = _member(workspace, 15)
        created = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": _root_id(session_client, workspace), "name": "Notes", "node_type": "file"},
            format="json",
        )
        node_id = created.data["id"]
        saved = session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {"description_html": "<p>Hello</p>", "description_json": {"type": "doc"}},
            format="json",
        )
        assert saved.status_code == status.HTTP_200_OK
        assert "Hello" in saved.data["description_html"]
        node_url = f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/"
        duplicate = session_client.patch(
            node_url + "description/",
            {"description_html": saved.data["description_html"], "description_json": saved.data["description_json"]},
            format="json",
        )
        assert duplicate.status_code == 200
        assert duplicate.data["base_version"] == saved.data["base_version"]
        normalized = session_client.patch(
            node_url + "description/",
            {
                "base_html": saved.data["description_html"],
                "description_html": '<p class="editor" data-id="generated">Hello</p>',
                "description_json": {"type": "doc", "content": [{"type": "paragraph", "attrs": {"textAlign": None}}]},
            },
            format="json",
        )
        assert normalized.status_code == 200
        assert normalized.data["base_version"] == saved.data["base_version"]
        assert normalized.data["description_html"] == saved.data["description_html"]
        assert len(session_client.get(node_url + "versions/").data) == 1
        events = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/audit/?node_id={node_id}").data["results"]
        assert [event["action"] for event in events].count("publish") == 1
        first = _age_latest_version(node_id)

        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {"description_html": "<p>Goodbye</p>", "description_json": {"type": "doc"}},
            format="json",
        )
        _age_latest_version(node_id)
        restored = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/versions/",
            {"version_id": str(first.id)},
            format="json",
        )
        assert restored.status_code == status.HTTP_200_OK
        assert "Hello" in restored.data["description_html"]

        session_client.put(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/access/",
            {"member_id": str(other.id), "access": "visible"},
            format="json",
        )
        session_client.force_authenticate(user=other)
        denied = session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {"description_html": "<p>Nope</p>", "description_json": {}},
            format="json",
        )
        assert denied.status_code == status.HTTP_403_FORBIDDEN

        session_client.force_authenticate(user=create_user)
        session_client.put(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/access/",
            {"member_id": str(other.id), "access": "editable"},
            format="json",
        )
        session_client.force_authenticate(user=other)
        still_denied = session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {"description_html": "<p>Nope</p>", "description_json": {}},
            format="json",
        )
        assert still_denied.status_code == status.HTTP_403_FORBIDDEN

    def test_locked_or_archived_files_leave_the_tree_and_reject_saves(self, session_client, workspace):
        created = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": _root_id(session_client, workspace), "name": "Locked", "node_type": "file"},
            format="json",
        )
        node_id = created.data["id"]
        locked = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/state/",
            {"is_locked": True},
            format="json",
        )
        assert locked.status_code == status.HTTP_200_OK
        blocked = session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {"description_html": "<p>Hello</p>", "description_json": {}},
            format="json",
        )
        assert blocked.status_code == status.HTTP_400_BAD_REQUEST

        session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/state/",
            {"is_locked": False, "archived": True},
            format="json",
        )
        listing = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/")
        assert node_id not in {node["id"] for node in listing.data}
        archived = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/?archived=1")
        assert node_id in {node["id"] for node in archived.data}

    def test_search_hides_private_files_and_duplicate_starts_fresh(self, session_client, workspace, create_user):
        WorkspaceMember.objects.filter(workspace=workspace, member=create_user).update(role=15)
        other = _member(workspace, 15)
        created = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": _root_id(session_client, workspace), "name": "Secret manual", "node_type": "file"},
            format="json",
        )
        node_id = created.data["id"]
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {"description_html": "<p>classified</p>", "description_json": {}},
            format="json",
        )
        session_client.force_authenticate(user=other)
        hidden = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/search/?q=classified")
        assert node_id not in {node["id"] for node in hidden.data}

        session_client.force_authenticate(user=create_user)
        session_client.put(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/access/",
            {"member_id": str(other.id), "access": "visible"},
            format="json",
        )
        session_client.force_authenticate(user=other)
        found = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/search/?q=classified")
        assert node_id in {node["id"] for node in found.data}
        destination = WikiNode.objects.create(
            workspace=workspace,
            parent=ensure_wiki_root(workspace),
            owned_by=other,
            name="Copy destination",
            node_type=WikiNode.FOLDER,
        )
        copied = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/duplicate/",
            {"parent_id": str(destination.id)},
            format="json",
        )
        assert copied.status_code == status.HTTP_201_CREATED
        assert copied.data["is_creator"] is True

        session_client.force_authenticate(user=_member(workspace, 15))
        invisible_copy = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{copied.data['id']}/")
        assert invisible_copy.status_code == status.HTTP_404_NOT_FOUND

    def test_favorite_uses_the_file_name_and_hides_private_files(self, session_client, workspace, create_user):
        other = _member(workspace, 15)
        created = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": _root_id(session_client, workspace), "name": "Field notes", "node_type": "file"},
            format="json",
        )
        node_id = created.data["id"]
        session_client.force_authenticate(user=other)
        hidden = session_client.post(
            f"/api/workspaces/{workspace.slug}/user-favorites/",
            {"entity_type": "wiki", "entity_identifier": node_id},
            format="json",
        )
        assert hidden.status_code == status.HTTP_404_NOT_FOUND

        session_client.force_authenticate(user=create_user)
        saved = session_client.post(
            f"/api/workspaces/{workspace.slug}/user-favorites/",
            {"entity_type": "wiki", "entity_identifier": node_id},
            format="json",
        )
        assert saved.status_code == status.HTTP_200_OK
        assert saved.data["entity_data"]["name"] == "Field notes"


def _file(client, workspace, name="Notes"):
    created = client.post(
        f"/api/workspaces/{workspace.slug}/wiki/nodes/",
        {"parent_id": _root_id(client, workspace), "name": name, "node_type": "file"},
        format="json",
    )
    assert created.status_code == status.HTTP_201_CREATED
    return created.data["id"]


def _grant(client, workspace, node_id, member, access):
    response = client.put(
        f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/access/",
        {"member_id": str(member.id), "access": access},
        format="json",
    )
    assert response.status_code == status.HTTP_200_OK


@pytest.mark.contract
class TestWikiChangeRequest:
    def test_draft_does_not_change_published_body_until_merge(self, session_client, workspace, create_user):
        other = _member(workspace, 15)
        node_id = _file(session_client, workspace)
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {"description_html": "<p>Published</p>", "description_json": {"type": "doc"}},
            format="json",
        )
        _grant(session_client, workspace, node_id, other, "editable")
        session_client.force_authenticate(user=other)
        opened = session_client.post(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/", format="json")
        assert opened.status_code == status.HTTP_201_CREATED
        change_id = opened.data["id"]
        again = session_client.post(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/", format="json")
        assert again.status_code == status.HTTP_200_OK
        assert again.data["id"] == change_id

        saved = session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"description_html": "<p>Proposal</p>", "description_json": {"type": "doc"}},
            format="json",
        )
        assert saved.status_code == status.HTTP_200_OK
        session_client.force_authenticate(user=create_user)
        published = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/")
        assert "Published" in published.data["description_html"]
        assert "Proposal" not in published.data["description_html"]

        session_client.force_authenticate(user=other)
        submitted = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "submit"},
            format="json",
        )
        assert submitted.data["status"] == "in_review"
        session_client.force_authenticate(user=create_user)
        merged = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "merge"},
            format="json",
        )
        assert merged.status_code == status.HTTP_200_OK
        assert merged.data["status"] == "merged"
        published = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/")
        assert "Proposal" in published.data["description_html"]
        versions = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/versions/")
        assert change_id in {version["change_request"] for version in versions.data}

    def test_stale_editor_save_cannot_overwrite_a_merge(self, session_client, workspace, create_user):
        other = _member(workspace, 15)
        node_id = _file(session_client, workspace, "Stale")
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {"description_html": "<p>Published</p>", "description_json": {"type": "doc"}},
            format="json",
        )
        _grant(session_client, workspace, node_id, other, "editable")
        session_client.force_authenticate(user=other)
        opened = session_client.post(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/", format="json")
        change_id = opened.data["id"]
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"description_html": "<p>Proposal</p>", "description_json": {"type": "doc"}},
            format="json",
        )
        session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "submit"},
            format="json",
        )
        session_client.force_authenticate(user=create_user)
        merged = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "merge"},
            format="json",
        )
        assert merged.status_code == status.HTTP_200_OK
        published = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/")
        stale = session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {
                "description_html": "<p>Published</p>",
                "description_json": {"type": "doc"},
                "base_html": "<p>Published</p>",
            },
            format="json",
        )
        assert stale.status_code == status.HTTP_409_CONFLICT
        published = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/")
        assert "Proposal" in published.data["description_html"]

        saved = session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {
                "description_html": "<p>After</p>",
                "description_json": {"type": "doc"},
                "base_html": published.data["description_html"],
            },
            format="json",
        )
        assert saved.status_code == status.HTTP_200_OK
        versions = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/versions/")
        merge_version = next(version for version in versions.data if version["change_request"] == change_id)
        assert "Proposal" in merge_version["description_html"]
        assert any("After" in version["description_html"] for version in versions.data)

    def test_visible_member_cannot_open_a_change_and_stale_merge_is_blocked(
        self, session_client, workspace, create_user
    ):
        other = _member(workspace, 15)
        node_id = _file(session_client, workspace, "Shared")
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {"description_html": "<p>One</p>", "description_json": {}},
            format="json",
        )
        _grant(session_client, workspace, node_id, other, "visible")
        session_client.force_authenticate(user=other)
        denied = session_client.post(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/", format="json")
        assert denied.status_code == status.HTTP_403_FORBIDDEN

        session_client.force_authenticate(user=create_user)
        _grant(session_client, workspace, node_id, other, "editable")
        session_client.force_authenticate(user=other)
        opened = session_client.post(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/", format="json")
        change_id = opened.data["id"]
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"description_html": "<p>Two</p>", "description_json": {}},
            format="json",
        )
        session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "submit"},
            format="json",
        )
        session_client.force_authenticate(user=create_user)
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {"description_html": "<p>Three</p>", "description_json": {}},
            format="json",
        )
        blocked = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "merge"},
            format="json",
        )
        assert blocked.status_code == status.HTTP_409_CONFLICT
        published = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/")
        assert "Three" in published.data["description_html"]
        assert "Two" not in published.data["description_html"]

        returned = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "return", "comment": "Please rebase"},
            format="json",
        )
        assert returned.data["status"] == "changes_requested"
        session_client.force_authenticate(user=other)
        edited = session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"description_html": "<p>Four</p>", "description_json": {}},
            format="json",
        )
        assert edited.status_code == status.HTTP_200_OK

    def test_downgraded_author_cannot_update_but_creator_can_still_merge(self, session_client, workspace, create_user):
        other = _member(workspace, 15)
        node_id = _file(session_client, workspace, "Review")
        _grant(session_client, workspace, node_id, other, "editable")
        session_client.force_authenticate(user=other)
        opened = session_client.post(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/", format="json")
        change_id = opened.data["id"]
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"description_html": "<p>Ready</p>", "description_json": {}},
            format="json",
        )
        session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "submit"},
            format="json",
        )
        withdrawn = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "withdraw"},
            format="json",
        )
        assert withdrawn.data["status"] == "draft"
        session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "submit"},
            format="json",
        )
        session_client.force_authenticate(user=create_user)
        _grant(session_client, workspace, node_id, other, "visible")
        session_client.force_authenticate(user=other)
        denied = session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"description_html": "<p>Late</p>", "description_json": {}},
            format="json",
        )
        assert denied.status_code == status.HTTP_403_FORBIDDEN
        session_client.force_authenticate(user=create_user)
        merged = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "merge"},
            format="json",
        )
        assert merged.status_code == status.HTTP_200_OK
        published = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/")
        assert "Ready" in published.data["description_html"]


def _paragraph(block_id, text):
    return {"type": "paragraph", "attrs": {"id": block_id}, "content": [{"type": "text", "text": text}]}


def _doc(*blocks):
    return {"type": "doc", "content": list(blocks)}


@pytest.mark.contract
class TestWikiConflict:
    def test_disjoint_block_edits_merge_automatically(self, session_client, workspace, create_user):
        other = _member(workspace, 15)
        node_id = _file(session_client, workspace, "Blocks")
        baseline = _doc(_paragraph("a", "Alpha"), _paragraph("b", "Beta"))
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {"description_html": "<p>Alpha</p><p>Beta</p>", "description_json": baseline},
            format="json",
        )
        _grant(session_client, workspace, node_id, other, "editable")
        session_client.force_authenticate(user=other)
        opened = session_client.post(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/", format="json")
        change_id = opened.data["id"]
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {
                "description_html": "<p>Alpha</p><p>Beta draft</p>",
                "description_json": _doc(_paragraph("a", "Alpha"), _paragraph("b", "Beta draft")),
            },
            format="json",
        )
        session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "submit"},
            format="json",
        )
        session_client.force_authenticate(user=create_user)
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {
                "description_html": "<p>Alpha current</p><p>Beta</p>",
                "description_json": _doc(_paragraph("a", "Alpha current"), _paragraph("b", "Beta")),
            },
            format="json",
        )
        merged = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "merge"},
            format="json",
        )
        assert merged.status_code == status.HTTP_200_OK
        published = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/")
        assert "Alpha current" in published.data["description_html"]
        assert "Beta draft" in published.data["description_html"]

    def test_consecutive_changes_to_same_block_merge_without_conflicts(self, session_client, workspace, create_user):
        author = _member(workspace, 15)
        node_id = _file(session_client, workspace, "Versions")
        node_url = f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/"
        changes_url = node_url + "changes/"
        assert (
            session_client.patch(
                node_url + "description/",
                {"description_html": "<p>Version 1</p>", "description_json": _doc(_paragraph("v", "Version 1"))},
                format="json",
            ).status_code
            == 200
        )
        _grant(session_client, workspace, node_id, author, "editable")

        for version in (2, 3):
            session_client.force_authenticate(user=author)
            opened = session_client.post(changes_url, format="json")
            assert opened.status_code == 201
            change_url = changes_url + f"{opened.data['id']}/"
            text = f"Version {version}"
            draft = {"description_html": f"<p>{text}</p>", "description_json": _doc(_paragraph("v", text))}
            assert session_client.patch(change_url, draft, format="json").status_code == 200
            submitted = session_client.post(change_url, {"action": "submit"}, format="json")
            assert submitted.status_code == 200
            assert submitted.data["conflict_count"] == 0

            session_client.force_authenticate(user=create_user)
            # The reviewer can publish an adjusted version of the same line.
            published = f"{text} published"
            merged = session_client.post(
                change_url,
                {
                    "action": "merge",
                    "description_html": f"<p>{published}</p>",
                    "description_json": _doc(_paragraph("v", published)),
                },
                format="json",
            )
            assert merged.status_code == 200
            assert merged.data["conflict_count"] == 0
            assert session_client.get(node_url).data["description_html"] == f'<p data-id="v">{published}</p>'

    def test_overlapping_block_stays_blocked_until_the_creator_chooses(self, session_client, workspace, create_user):
        other = _member(workspace, 15)
        node_id = _file(session_client, workspace, "Overlap")
        baseline = _doc(_paragraph("a", "Alpha"), _paragraph("b", "Beta"))
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {"description_html": "<p>Alpha</p><p>Beta</p>", "description_json": baseline},
            format="json",
        )
        _grant(session_client, workspace, node_id, other, "editable")
        session_client.force_authenticate(user=other)
        opened = session_client.post(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/", format="json")
        change_id = opened.data["id"]
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {
                "description_html": "<p>Alpha draft</p><p>Beta</p>",
                "description_json": _doc(_paragraph("a", "Alpha draft"), _paragraph("b", "Beta")),
            },
            format="json",
        )
        session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "submit"},
            format="json",
        )
        session_client.force_authenticate(user=create_user)
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {
                "description_html": "<p>Alpha current</p><p>Beta</p>",
                "description_json": _doc(_paragraph("a", "Alpha current"), _paragraph("b", "Beta")),
            },
            format="json",
        )
        blocked = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "merge"},
            format="json",
        )
        assert blocked.status_code == status.HTTP_409_CONFLICT
        changes_url = f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/"
        change_url = changes_url + f"{change_id}/"
        listed = session_client.get(changes_url).data[0]
        assert listed["status"] == "conflict"
        assert listed["can_merge"]
        assert listed["conflict_count"] == 1
        session_client.force_authenticate(user=other)
        assert session_client.get(changes_url).data[0]["can_withdraw"]
        assert session_client.post(change_url, {"action": "withdraw"}, format="json").data["status"] == "draft"
        assert session_client.post(change_url, {"action": "submit"}, format="json").status_code == 200
        session_client.force_authenticate(user=create_user)
        resolved = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {
                "action": "merge",
                "resolutions": [{"id": "a", "choice": "draft"}],
                "description_html": "<p>Alpha draft</p><p>Beta</p>",
                "description_json": _doc(_paragraph("a", "Alpha draft"), _paragraph("b", "Beta")),
            },
            format="json",
        )
        assert resolved.status_code == status.HTTP_200_OK
        published = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/")
        assert "Alpha draft" in published.data["description_html"]
        assert "Alpha current" not in published.data["description_html"]
        assert "Beta" in published.data["description_html"]


def _notices(user, node_id, field=None):
    query = Notification.objects.filter(receiver=user, entity_name="wiki", entity_identifier=node_id)
    if field is not None:
        query = query.filter(data__wiki__field=field)
    return query


@pytest.mark.contract
class TestWikiNotifications:
    def test_invisible_member_receives_no_content_notification(self, session_client, workspace, create_user):
        author = _member(workspace, 15)
        outsider = _member(workspace, 15)
        node_id = _file(session_client, workspace, "Review notes")
        _grant(session_client, workspace, node_id, author, "editable")
        session_client.force_authenticate(user=author)
        opened = session_client.post(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/", format="json")
        change_id = opened.data["id"]
        session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"description_html": "<p>Proposal</p>", "description_json": {"type": "doc"}},
            format="json",
        )
        submitted = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "submit"},
            format="json",
        )
        assert submitted.status_code == status.HTTP_200_OK

        session_client.force_authenticate(user=create_user)
        inbox = session_client.get(f"/api/workspaces/{workspace.slug}/users/notifications/")
        assert inbox.status_code == status.HTTP_200_OK
        assert any(
            item["entity_name"] == "wiki" and item["data"]["wiki"]["field"] == "submitted" for item in inbox.data
        )
        assert _notices(create_user, node_id, "submitted").count() == 1
        assert _notices(author, node_id, "submitted").count() == 0
        assert _notices(outsider, node_id).count() == 0

        _grant(session_client, workspace, node_id, author, "invisible")
        returned = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "return", "comment": "Hold"},
            format="json",
        )
        assert returned.status_code == status.HTTP_200_OK
        assert _notices(author, node_id, "returned").count() == 0
        session_client.force_authenticate(user=author)
        hidden = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/")
        assert hidden.status_code == status.HTTP_404_NOT_FOUND

    def test_visible_downgrade_blocks_the_draft_but_review_continues(self, session_client, workspace, create_user):
        author = _member(workspace, 15)
        node_id = _file(session_client, workspace, "Shared draft")
        _grant(session_client, workspace, node_id, author, "editable")
        session_client.force_authenticate(user=author)
        opened = session_client.post(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/", format="json")
        change_id = opened.data["id"]
        submitted = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "submit"},
            format="json",
        )
        assert submitted.status_code == status.HTTP_200_OK
        session_client.force_authenticate(user=create_user)
        _grant(session_client, workspace, node_id, author, "visible")
        session_client.force_authenticate(user=author)
        blocked = session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"description_html": "<p>Later</p>", "description_json": {"type": "doc"}},
            format="json",
        )
        assert blocked.status_code == status.HTTP_403_FORBIDDEN
        session_client.force_authenticate(user=create_user)
        returned = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "return", "comment": "Still open"},
            format="json",
        )
        assert returned.status_code == status.HTTP_200_OK
        assert _notices(author, node_id, "returned").count() == 1
        closed = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "close"},
            format="json",
        )
        assert closed.status_code == status.HTTP_200_OK
        assert _notices(author, node_id, "closed").count() == 1

    def test_access_lock_and_archive_notify_only_people_who_can_view(self, session_client, workspace, create_user):
        author = _member(workspace, 15)
        hidden = _member(workspace, 15)
        node_id = _file(session_client, workspace, "Guarded")
        denied = session_client.put(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/access/",
            {"member_id": str(hidden.id), "access": "invisible"},
            format="json",
        )
        assert denied.status_code == status.HTTP_200_OK
        assert _notices(hidden, node_id, "access").count() == 0
        _grant(session_client, workspace, node_id, author, "editable")
        assert _notices(author, node_id, "access").count() == 1

        session_client.force_authenticate(user=author)
        opened = session_client.post(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/", format="json")
        change_id = opened.data["id"]
        session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{change_id}/",
            {"action": "submit"},
            format="json",
        )
        session_client.force_authenticate(user=create_user)
        locked = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/state/",
            {"is_locked": True},
            format="json",
        )
        assert locked.status_code == status.HTTP_200_OK
        archived = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/state/",
            {"archived": True},
            format="json",
        )
        assert archived.status_code == status.HTTP_200_OK
        assert _notices(author, node_id, "locked").count() == 1
        assert _notices(author, node_id, "archived").count() == 1
        assert _notices(hidden, node_id).count() == 0

    def test_folder_loses_create_but_keeps_existing_children(self, session_client, workspace, create_user):
        author = _member(workspace, 15)
        folder = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": _root_id(session_client, workspace), "name": "Shared shelf", "node_type": "folder"},
            format="json",
        )
        folder_id = folder.data["id"]
        _grant(session_client, workspace, folder_id, author, "editable")
        session_client.force_authenticate(user=author)
        child = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": folder_id, "name": "Kept", "node_type": "file"},
            format="json",
        )
        assert child.status_code == status.HTTP_201_CREATED
        session_client.force_authenticate(user=create_user)
        _grant(session_client, workspace, folder_id, author, "visible")
        session_client.force_authenticate(user=author)
        blocked = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/",
            {"parent_id": folder_id, "name": "Blocked", "node_type": "file"},
            format="json",
        )
        assert blocked.status_code == status.HTTP_400_BAD_REQUEST
        kept = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{child.data['id']}/")
        assert kept.status_code == status.HTTP_200_OK

    def test_search_recent_favorite_and_duplicate_follow_access(self, session_client, workspace, create_user):
        reader = _member(workspace, 15)
        node_id = _file(session_client, workspace, "Classified notes")
        described = session_client.patch(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/description/",
            {"description_html": "<p>classified phrase</p>", "description_json": {"type": "doc"}},
            format="json",
        )
        assert described.status_code == status.HTTP_200_OK
        _grant(session_client, workspace, node_id, reader, "visible")
        session_client.force_authenticate(user=reader)
        opened = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/")
        assert opened.status_code == status.HTTP_200_OK
        found = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/search/?q=classified")
        recent = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/recent/")
        saved = session_client.post(
            f"/api/workspaces/{workspace.slug}/user-favorites/",
            {"entity_type": "wiki", "entity_identifier": node_id},
            format="json",
        )
        assert node_id in {item["id"] for item in found.data}
        assert node_id in {item["id"] for item in recent.data}
        assert saved.status_code == status.HTTP_200_OK

        session_client.force_authenticate(user=create_user)
        _grant(session_client, workspace, node_id, reader, "invisible")
        session_client.force_authenticate(user=reader)
        hidden_search = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/search/?q=classified")
        hidden_recent = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/recent/")
        favorites = session_client.get(f"/api/workspaces/{workspace.slug}/user-favorites/")
        hidden_row = next(item for item in favorites.data if item["entity_identifier"] == node_id)
        assert hidden_row["entity_data"] is None
        session_client.delete(f"/api/workspaces/{workspace.slug}/user-favorites/{saved.data['id']}/")
        hidden_favorite = session_client.post(
            f"/api/workspaces/{workspace.slug}/user-favorites/",
            {"entity_type": "wiki", "entity_identifier": node_id},
            format="json",
        )
        copied = session_client.post(
            f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/duplicate/",
            format="json",
        )
        assert hidden_search.data == []
        assert node_id not in {item["id"] for item in hidden_recent.data}
        assert hidden_favorite.status_code == status.HTTP_404_NOT_FOUND
        assert copied.status_code == status.HTTP_404_NOT_FOUND


@pytest.fixture(params=["web", "token"])
def wiki_permission_client(request, workspace):
    prefix = "/api/v1" if request.param == "token" else "/api"
    base = f"{prefix}/workspaces/{workspace.slug}/wiki/"

    def client_for(user):
        client = APIClient()
        if request.param == "token":
            token = APIToken.objects.create(user=user, token=uuid.uuid4().hex)
            client.credentials(HTTP_X_API_KEY=token.token)
        else:
            client.force_authenticate(user=user)
        return client

    return base, client_for


@pytest.mark.contract
def test_wiki_ancestor_can_finish_an_existing_request_and_delete_a_subtree(workspace, wiki_permission_client):
    base, client_for = wiki_permission_client
    ancestor, author = _member(workspace, 15), _member(workspace, 15)
    client, author_client = client_for(ancestor), client_for(author)
    root = ensure_wiki_root(workspace)
    folder = WikiNode.objects.create(
        workspace=workspace, parent=root, owned_by=workspace.owner, name="Folder", node_type=WikiNode.FOLDER
    )
    WikiNodePermission.objects.create(workspace=workspace, node=folder, member=author, access="editable")
    WikiNodePermission.objects.create(workspace=workspace, node=folder, member=ancestor, access="editable")
    nested = author_client.post(
        base + "nodes/", {"parent_id": str(folder.id), "name": "Nested", "node_type": "folder"}, format="json"
    ).data
    file = author_client.post(
        base + "nodes/", {"parent_id": nested["id"], "name": "Document", "node_type": "file"}, format="json"
    ).data
    file_url = base + f"nodes/{file['id']}/"
    draft = client.post(file_url + "changes/", format="json")
    assert draft.status_code == 201
    draft_url = file_url + f"changes/{draft.data['id']}/"
    legacy = WikiNodePermission.objects.create(
        workspace=workspace, node_id=file["id"], member=ancestor, access="invisible"
    )

    owner_client = client_for(workspace.owner)
    assert (
        owner_client.patch(base + f"nodes/{folder.id}/", {"owned_by": str(ancestor.id)}, format="json").status_code
        == 200
    )
    body = {"description_html": "<p>Update</p>", "description_json": {}}
    assert client.get(file_url).data["can_edit_body"]
    assert client.patch(file_url + "description/", body, format="json").status_code == 200
    assert client.patch(draft_url, body, format="json").data["can_submit"]
    assert client.post(draft_url, {"action": "submit"}, format="json").data["status"] == "in_review"
    assert client.post(draft_url, {"action": "merge"}, format="json").data["status"] == "merged"
    assert not next(row for row in owner_client.get(file_url + "access/").data if row["id"] == str(ancestor.id))[
        "can_set_invisible"
    ]
    denied = author_client.put(
        file_url + "access/", {"member_id": str(ancestor.id), "access": "invisible"}, format="json"
    )
    assert denied.status_code == 400
    legacy.refresh_from_db()
    assert legacy.access == "invisible"
    audit = StringIO()
    call_command("audit_wiki_ancestor_grants", workspace.slug, stdout=audit)
    assert [(row["grant_id"], row["ancestor_id"]) for row in json.loads(audit.getvalue())] == [
        (str(legacy.id), str(folder.id))
    ]
    assert client.delete(file_url).status_code == 204

    assert client.delete(base + f"nodes/{folder.id}/").status_code == 204
    assert {file["id"], nested["id"], str(folder.id)} == {item["id"] for item in client.get(base + "trash/").data}


@pytest.mark.contract
def test_wiki_owner_only_override_and_transfer(workspace, wiki_permission_client):
    base, client_for = wiki_permission_client
    creator, admin, recipient = _member(workspace, 15), _member(workspace, 20), _member(workspace, 15)
    owner_client, admin_client, recipient_client = map(client_for, (workspace.owner, admin, recipient))
    folder = WikiNode.objects.create(
        workspace=workspace, parent=ensure_wiki_root(workspace), owned_by=creator, name="Folder", node_type="folder"
    )
    file = WikiNode.objects.create(workspace=workspace, parent=folder, owned_by=creator, name="Doc", node_type="file")
    url = base + f"nodes/{file.id}/"
    assert admin_client.get(url).status_code == 404
    WikiNodePermission.objects.create(workspace=workspace, node=folder, member=admin, access="editable")
    WikiNodePermission.objects.create(workspace=workspace, node=folder, member=recipient, access="visible")
    body = {"description_html": "<p>Existing</p>", "description_json": {}}
    assert admin_client.patch(url + "description/", body, format="json").status_code == 403
    assert (
        admin_client.put(
            url + "access/", {"member_id": str(recipient.id), "access": "editable"}, format="json"
        ).status_code
        == 403
    )
    assert admin_client.delete(url).status_code == 403
    assert owner_client.patch(url + "description/", body, format="json").status_code == 200
    assert (
        owner_client.put(url + "access/", {"member_id": str(admin.id), "access": "editable"}, format="json").status_code
        == 200
    )
    draft = admin_client.post(url + "changes/", format="json")
    assert draft.status_code == 201
    change = url + f"changes/{draft.data['id']}/"
    assert admin_client.post(change, {"action": "submit"}, format="json").status_code == 200
    assert admin_client.post(change, {"action": "merge"}, format="json").status_code == 403

    assert recipient_client.patch(url, {"owned_by": str(recipient.id)}, format="json").status_code == 403
    versions = owner_client.get(url + "versions/").data
    assert versions
    assert owner_client.patch(url, {"owned_by": str(recipient.id)}, format="json").status_code == 200
    assert recipient_client.get(url).data["can_edit_body"]
    assert recipient_client.get(url + "versions/").data == versions
    assert recipient_client.get(url + "changes/").data[0]["id"] == draft.data["id"]
    assert recipient_client.post(change, {"action": "merge"}, format="json").data["status"] == "merged"
    assert recipient_client.patch(url, {"owned_by": str(admin.id)}, format="json").status_code == 403
    assert (
        recipient_client.patch(
            url + "description/", {"description_html": "<p>Transferred</p>"}, format="json"
        ).status_code
        == 200
    )
    assert owner_client.delete(url).status_code == 204


@pytest.mark.contract
def test_wiki_critical_approval_and_trash(workspace, wiki_permission_client):
    base, client_for = wiki_permission_client
    creator, signer, signer_b, admin = (
        _member(workspace, 15),
        _member(workspace, 15),
        _member(workspace, 15),
        _member(workspace, 20),
    )
    owner_client, creator_client, signer_client, second_signer, admin_client = map(
        client_for, (workspace.owner, creator, signer, signer_b, admin)
    )
    folder = WikiNode.objects.create(
        workspace=workspace, parent=ensure_wiki_root(workspace), owned_by=creator, name="Folder", node_type="folder"
    )
    file = WikiNode.objects.create(
        workspace=workspace,
        parent=folder,
        owned_by=creator,
        name="Critical",
        node_type="file",
        description_html="<p>Published</p>",
    )
    normal = WikiNode.objects.create(
        workspace=workspace, parent=folder, owned_by=creator, name="Normal", node_type="file"
    )
    url = base + f"nodes/{file.id}/"
    trash_url = base + "trash/"
    signers = {"critical_signers": [str(signer.id), str(signer_b.id)]}
    body = {"description_html": "<p>Approved</p>", "description_json": {}}
    assert creator_client.patch(url, signers, format="json").status_code == 403
    assert owner_client.patch(url, signers, format="json").data["is_critical"]
    for actor in (owner_client, creator_client):
        assert actor.patch(url + "description/", body, format="json").status_code == 403
        assert actor.post(url + "versions/", {"version_id": str(uuid.uuid4())}, format="json").status_code == 403

    draft = owner_client.post(url + "changes/", format="json").data
    change_url = url + f"changes/{draft['id']}/"
    assert signer_client.get(url + "changes/").data == []
    assert owner_client.patch(change_url, body, format="json").status_code == 200
    assert owner_client.post(change_url, {"action": "submit"}, format="json").status_code == 200
    assert signer_client.get(url + "changes/").data[0]["merge_plan"] is not None
    assert creator_client.post(change_url, {"action": "merge"}, format="json").status_code == 403
    first = owner_client.post(change_url, {"action": "merge"}, format="json").data
    assert first["status"] == "in_review"
    assert first["approval_count"] == 1
    assert owner_client.get(url).data["description_html"] == "<p>Published</p>"
    assert signer_client.post(change_url, {"action": "merge"}, format="json").status_code == 409
    approve = {"action": "merge", "approval_basis": first["approval_basis"]}
    assert signer_client.post(change_url, approve, format="json").data["approval_count"] == 2
    assert second_signer.post(change_url, approve, format="json").data["status"] == "merged"
    assert same_wiki_html(owner_client.get(url).data["description_html"], body["description_html"])

    normal_url = base + f"nodes/{normal.id}/"
    assert creator_client.patch(normal_url + "description/", body, format="json").status_code == 200
    assert creator_client.delete(normal_url).status_code == 204
    assert admin_client.get(trash_url).data == []
    normal_preview = trash_url + f"{normal.id}/"
    assert admin_client.get(normal_preview).status_code == 404
    assert same_wiki_html(owner_client.get(normal_preview).data["description_html"], body["description_html"])
    assert owner_client.post(normal_url + "restore/").status_code == 200

    assert creator_client.delete(base + f"nodes/{folder.id}/").data["error"] == "folder_has_critical_files"
    open_body_draft = creator_client.post(url + "changes/", format="json").data["id"]
    deletion = creator_client.delete(url)
    assert deletion.status_code == 201
    assert creator_client.delete(url).data["change_id"] == deletion.data["change_id"]
    deletion_url = url + f"changes/{deletion.data['change_id']}/"
    assert signer_client.get(url + "changes/").data[0]["is_deletion"]
    assert owner_client.get(trash_url).data == []
    assert owner_client.get(url).status_code == 200
    first = signer_client.post(deletion_url, {"action": "merge"}, format="json").data
    approve = {"action": "merge", "approval_basis": first["approval_basis"]}
    assert owner_client.post(deletion_url, approve, format="json").data["approval_count"] == 2
    assert owner_client.get(url).status_code == 200
    assert second_signer.post(deletion_url, approve, format="json").data["status"] == "merged"
    assert owner_client.get(url).status_code == 404
    assert creator_client.get(trash_url).data[0]["id"] == str(file.id)
    assert admin_client.get(trash_url).data == []
    assert owner_client.post(url + "restore/").status_code == 200
    assert open_body_draft in {item["id"] for item in creator_client.get(url + "changes/").data}


@pytest.mark.contract
def test_wiki_block_patch_through_token_api(session_client, workspace, create_user):
    editor = _member(workspace, 15)
    node_id = _file(session_client, workspace)
    _grant(session_client, workspace, node_id, editor, "editable")

    def token_client(user):
        token = APIToken.objects.create(label="Wiki block tests", user=user, token=uuid.uuid4().hex)
        client = APIClient()
        client.credentials(HTTP_X_API_KEY=token.token)
        return client

    creator_client, editor_client = token_client(create_user), token_client(editor)
    node_url = f"/api/v1/workspaces/{workspace.slug}/wiki/nodes/{node_id}/"
    anchor = '<p data-id="anchor"><strong>0.8 结尾</strong></p>'
    long_text = "原文" * 55_000
    html = f"<p>开头</p><p>{long_text}</p>{anchor}<p>重复</p><p>重复</p>"
    content = [
        {"type": "paragraph", "content": [{"type": "text", "text": "开头"}]},
        {"type": "paragraph", "content": [{"type": "text", "text": long_text}]},
        {
            "type": "paragraph",
            "attrs": {"id": "anchor"},
            "content": [{"type": "text", "marks": [{"type": "bold"}], "text": "0.8 结尾"}],
        },
        {"type": "paragraph", "content": [{"type": "text", "text": "重复"}]},
        {"type": "paragraph", "content": [{"type": "text", "text": "重复"}]},
    ]
    body = {"description_html": html, "description_json": {"type": "doc", "content": content}}
    assert creator_client.patch(node_url + "description/", body, format="json").status_code == 200
    normalized = creator_client.get(node_url).data
    version = normalized["base_version"]
    assert normalized["description_html"].count("data-id=") == len(content)
    html = normalized["description_html"]
    body["description_json"] = normalized["description_json"]
    content = body["description_json"]["content"]
    addition = "<h3>新章节</h3><ol>" + "".join(f"<li>事项 {i}</li>" for i in range(1, 6)) + "</ol>"
    edits = [{"original": anchor, "replacement": anchor + addition}]
    patch = {"base_version": version, "edits": edits}
    assert editor_client.patch(node_url + "description/", patch, format="json").status_code == 403

    opened = editor_client.post(node_url + "changes/", {"include_content": False}, format="json")
    assert opened.status_code == 201
    assert len(opened.content) < 2000
    assert opened.data["can_edit"] is True
    assert opened.data["conflict_count"] == 0
    change_url = node_url + f"changes/{opened.data['id']}/"
    web_summaries = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/?view=summary")
    assert len(web_summaries.content) < 2000
    assert web_summaries.data[0]["id"] == opened.data["id"]
    assert "description_html" not in web_summaries.data[0]
    assert "merge_plan" not in web_summaries.data[0]
    detail = session_client.get(f"/api/workspaces/{workspace.slug}/wiki/nodes/{node_id}/changes/{opened.data['id']}/")
    assert detail.data["description_html"] == html
    assert detail.data["merge_plan"]["conflicts"] == []
    expanded = editor_client.post(node_url + "changes/", {"include_content": True}, format="json")
    assert expanded.data["id"] == opened.data["id"]
    assert expanded.data["description_html"] == html
    assert expanded.data["merge_plan"]["conflicts"] == []

    second_editor = _member(workspace, 15)
    _grant(session_client, workspace, node_id, second_editor, "editable")
    second = token_client(second_editor).post(node_url + "changes/", {"include_content": False}, format="json")
    assert second.status_code == 201
    second_url = node_url + f"changes/{second.data['id']}/"
    assert token_client(second_editor).post(second_url, {"action": "submit"}, format="json").status_code == 200
    summary = creator_client.get(node_url + "changes/?include_content=false")
    assert len(summary.content) < 2000
    assert {item["id"] for item in summary.data["results"]} == {opened.data["id"], second.data["id"]}
    assert summary.data["next_page"] is None
    assert all(
        set(item) == {"id", "status", "owned_by", "submitted_at", "updated_at", "conflict_count"}
        for item in summary.data["results"]
    )

    for invalid, reason in (("不存在", "original_not_found"), ("重复", "original_repeated")):
        failed = editor_client.patch(
            change_url, {"edits": [*edits, {"original": invalid, "replacement": "无法保存"}]}, format="json"
        )
        assert failed.status_code == 400
        assert failed.data["wiki_patch_error"] == {"index": 2, "reason": reason}
        published_failure = creator_client.patch(
            node_url + "description/",
            {"base_version": version, "edits": [{"original": invalid, "replacement": "无法保存"}]},
            format="json",
        )
        assert published_failure.status_code == 400
        assert published_failure.data["wiki_patch_error"] == {"index": 1, "reason": reason}
        unchanged = editor_client.get(node_url + "changes/").data[0]
        assert unchanged["description_html"] == html
        assert unchanged["description_json"] == body["description_json"]

    malformed = editor_client.patch(
        change_url,
        {"edits": [*edits, {"original": "开头", "replacement": "<h3>错位</h2>"}]},
        format="json",
    )
    assert malformed.status_code == 400
    assert malformed.data["wiki_patch_error"] == {"index": 2, "reason": "replacement_html"}

    saved = editor_client.patch(change_url, {"edits": edits}, format="json")
    assert saved.status_code == 200, saved.data
    draft_html = saved.data["description_html"]
    draft_blocks = saved.data["description_json"]["content"]
    heading, ordered_list = draft_blocks[3:5]
    added_html = addition.replace("<h3>", f'<h3 data-id="{heading["attrs"]["id"]}">').replace(
        "<ol>", f'<ol data-id="{ordered_list["attrs"]["id"]}">'
    )
    assert draft_html == html.replace(anchor, anchor + added_html)
    assert draft_blocks[:3] + draft_blocks[5:] == content
    assert heading["type"] == "heading"
    assert heading["attrs"]["level"] == 3
    assert ordered_list["type"] == "orderedList"
    assert len(ordered_list["content"]) == 5
    changed = [block for block in saved.data["merge_plan"]["blocks"] if block["change"] != "same"]
    assert [block["draft"] for block in changed] == [heading, ordered_list]
    assert all(block["baseline"] is None for block in changed)

    submitted = editor_client.post(change_url, {"action": "submit", "include_content": False}, format="json")
    assert submitted.data["status"] == "in_review"
    assert len(submitted.content) < 2000
    assert creator_client.get(node_url).data["description_html"] == html
    assert editor_client.patch(change_url, {"edits": edits}, format="json").status_code == 403

    published = creator_client.patch(
        node_url + "description/",
        {"base_version": version, "edits": [{"original": "开头", "replacement": "新开头"}]},
        format="json",
    )
    assert published.status_code == 200, published.data
    assert published.data["base_version"] != version
    assert creator_client.patch(node_url + "description/", patch, format="json").status_code == 409

    merged = creator_client.post(change_url, {"action": "merge", "include_content": True}, format="json")
    assert merged.status_code == 200, merged.data
    assert merged.data["status"] == "merged"
    assert merged.data["description_html"] == draft_html
    after_merge = creator_client.get(node_url).data
    assert after_merge["description_html"] == draft_html.replace(">开头</p>", ">新开头</p>", 1)
    assert after_merge["description_json"]["content"][1:] == draft_blocks[1:]
    versions = creator_client.get(node_url + "versions/").data
    normalized_on_open = creator_client.patch(
        node_url + "description/",
        {
            "base_html": after_merge["description_html"],
            "description_html": after_merge["description_html"].replace("<p ", '<p class="editor" ', 1),
            "description_json": after_merge["description_json"],
        },
        format="json",
    )
    assert normalized_on_open.status_code == 200
    assert normalized_on_open.data["base_version"] == after_merge["base_version"]
    assert creator_client.get(node_url + "versions/").data == versions
    remaining = next(item for item in creator_client.get(node_url + "changes/").data if item["id"] == second.data["id"])
    assert remaining["status"] == "in_review"
    assert remaining["conflict_count"] == 0


@pytest.mark.contract
def test_critical_creator_cannot_move_set_access_archive_or_rename(workspace, wiki_permission_client):
    base, client_for = wiki_permission_client
    creator, signer = _member(workspace, 15), _member(workspace, 15)
    owner_client, creator_client = client_for(workspace.owner), client_for(creator)
    root = ensure_wiki_root(workspace)
    folder = WikiNode.objects.create(
        workspace=workspace, parent=root, owned_by=creator, name="Target", node_type=WikiNode.FOLDER
    )
    for critical in (False, True):
        node = WikiNode.objects.create(
            workspace=workspace,
            parent=root,
            owned_by=creator,
            name="Master",
            node_type=WikiNode.FILE,
            critical_signers=[str(signer.id)] if critical else [],
        )
        url = base + f"nodes/{node.id}/"
        for method, path, data in (
            ("patch", "", {"parent_id": str(folder.id)}),
            ("put", "access/", {"member_id": str(signer.id), "access": "visible"}),
            ("post", "state/", {"archived": True}),
            ("post", "state/", {"archived": False}),
            ("patch", "", {"name": "Renamed"}),
        ):
            result = getattr(creator_client, method)(url + path, data, format="json")
            assert result.status_code == (403 if critical else 200), result.data
            if critical:
                assert getattr(owner_client, method)(url + path, data, format="json").status_code == 200


@pytest.mark.contract
def test_wiki_audit_delegate_reads_creation_and_trash_events_after_permanent_delete(workspace, wiki_permission_client):
    base, client_for = wiki_permission_client
    member = _member(workspace, 15)
    owner_client, member_client = client_for(workspace.owner), client_for(member)
    root = ensure_wiki_root(workspace)
    folder = WikiNode.objects.create(
        workspace=workspace, parent=root, owned_by=member, name="Folder", node_type=WikiNode.FOLDER
    )
    created = member_client.post(
        base + "nodes/", {"parent_id": str(folder.id), "name": "Sample", "node_type": "file"}, format="json"
    )
    assert created.status_code == 201
    node_id = created.data["id"]
    assert member_client.delete(base + f"nodes/{node_id}/").status_code == 204
    trash = base + f"trash/{node_id}/"
    assert member_client.delete(trash).status_code == 403
    query = base + f"audit/?node_id={node_id}"
    assert member_client.get(query).status_code == 403
    web_owner = APIClient()
    web_owner.force_authenticate(user=workspace.owner)
    assert (
        web_owner.put(
            f"/api/workspaces/{workspace.slug}/wiki/audit/", {"member_id": str(member.id)}, format="json"
        ).status_code
        == 204
    )
    token = "/api/v1/" in base
    assert member_client.get(query).status_code == (200 if token else 403)
    assert owner_client.delete(trash).status_code == 204
    audit = (member_client if token else owner_client).get(query).data["results"]
    assert [event["action"] for event in audit] == ["permanent_delete", "delete", "create"]
    assert [str(event["actor_id"]) for event in audit] == [str(workspace.owner_id), str(member.id), str(member.id)]
