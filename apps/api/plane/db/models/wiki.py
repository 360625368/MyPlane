# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.conf import settings
from django.db import models
from django.utils import timezone

from plane.utils.html_processor import strip_tags

from .base import BaseModel


def get_wiki_view_props():
    return {"full_width": False}


class WikiNode(BaseModel):
    FOLDER = "folder"
    FILE = "file"
    NODE_TYPE_CHOICES = ((FOLDER, "Folder"), (FILE, "File"))
    DEFAULT_SORT_ORDER = 65535

    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="wiki_nodes")
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="children",
    )
    name = models.CharField(max_length=255)
    node_type = models.CharField(max_length=16, choices=NODE_TYPE_CHOICES)
    is_root = models.BooleanField(default=False)
    owned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="wiki_nodes",
        null=True,
        blank=True,
    )
    sort_order = models.FloatField(default=DEFAULT_SORT_ORDER)
    description_json = models.JSONField(default=dict, blank=True)
    description_html = models.TextField(blank=True, default="<p></p>")
    description_stripped = models.TextField(blank=True, null=True)
    color = models.CharField(max_length=255, blank=True)
    logo_props = models.JSONField(default=dict)
    view_props = models.JSONField(default=get_wiki_view_props)
    is_locked = models.BooleanField(default=False)
    critical_signers = models.JSONField(default=list, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    archived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Wiki Node"
        verbose_name_plural = "Wiki Nodes"
        db_table = "wiki_nodes"
        ordering = ("sort_order", "created_at")
        constraints = [
            models.UniqueConstraint(
                fields=["workspace"],
                condition=models.Q(is_root=True, deleted_at__isnull=True),
                name="wiki_one_live_root_per_workspace",
            )
        ]

    def save(self, *args, **kwargs):
        html = self.description_html
        self.description_stripped = None if (html == "" or html is None) else strip_tags(html)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class WikiNodeVersion(BaseModel):
    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="wiki_node_versions")
    node = models.ForeignKey(WikiNode, on_delete=models.CASCADE, related_name="versions")
    owned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="wiki_node_versions",
    )
    last_saved_at = models.DateTimeField(default=timezone.now)
    change_request = models.ForeignKey(
        "db.WikiChangeRequest",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="published_versions",
    )
    description_json = models.JSONField(default=dict, blank=True)
    description_html = models.TextField(blank=True, default="<p></p>")
    description_stripped = models.TextField(blank=True, null=True)

    class Meta:
        verbose_name = "Wiki Node Version"
        verbose_name_plural = "Wiki Node Versions"
        db_table = "wiki_node_versions"
        ordering = ("-last_saved_at",)

    def save(self, *args, **kwargs):
        html = self.description_html
        self.description_stripped = None if (html == "" or html is None) else strip_tags(html)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.node_id} {self.last_saved_at}"


class WikiChangeRequest(BaseModel):
    DRAFT = "draft"
    IN_REVIEW = "in_review"
    CHANGES_REQUESTED = "changes_requested"
    CONFLICT = "conflict"
    MERGED = "merged"
    CLOSED = "closed"
    STATUS_CHOICES = (
        (DRAFT, "Draft"),
        (IN_REVIEW, "In review"),
        (CHANGES_REQUESTED, "Changes requested"),
        (CONFLICT, "Conflict"),
        (MERGED, "Merged"),
        (CLOSED, "Closed"),
    )
    OPEN_STATUSES = (DRAFT, IN_REVIEW, CHANGES_REQUESTED, CONFLICT)

    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="wiki_change_requests")
    node = models.ForeignKey(WikiNode, on_delete=models.CASCADE, related_name="change_requests")
    owned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="wiki_change_requests",
    )
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default=DRAFT)
    baseline_html = models.TextField(blank=True, default="<p></p>")
    baseline_json = models.JSONField(default=dict, blank=True)
    description_json = models.JSONField(default=dict, blank=True)
    description_html = models.TextField(blank=True, default="<p></p>")
    description_stripped = models.TextField(blank=True, null=True)
    is_deletion = models.BooleanField(default=False)
    approvals = models.JSONField(default=dict, blank=True)
    review_comment = models.TextField(blank=True, default="")
    submitted_at = models.DateTimeField(null=True, blank=True)
    merged_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Wiki Change Request"
        verbose_name_plural = "Wiki Change Requests"
        db_table = "wiki_change_requests"
        ordering = ("-updated_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["node", "owned_by", "is_deletion"],
                condition=models.Q(deleted_at__isnull=True)
                & models.Q(status__in=("draft", "in_review", "changes_requested", "conflict")),
                name="wiki_change_one_open_per_author",
            )
        ]

    def save(self, *args, **kwargs):
        html = self.description_html
        self.description_stripped = None if (html == "" or html is None) else strip_tags(html)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.node_id} {self.owned_by_id} {self.status}"


class WikiNodePermission(BaseModel):
    INVISIBLE = "invisible"
    VISIBLE = "visible"
    EDITABLE = "editable"
    ACCESS_CHOICES = ((INVISIBLE, "Invisible"), (VISIBLE, "Visible"), (EDITABLE, "Editable"))

    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="wiki_node_permissions")
    node = models.ForeignKey(WikiNode, on_delete=models.CASCADE, related_name="permissions")
    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="wiki_node_permissions",
    )
    access = models.CharField(max_length=16, choices=ACCESS_CHOICES)

    class Meta:
        verbose_name = "Wiki Node Permission"
        verbose_name_plural = "Wiki Node Permissions"
        db_table = "wiki_node_permissions"
        constraints = [
            models.UniqueConstraint(
                fields=["node", "member"],
                condition=models.Q(deleted_at__isnull=True),
                name="wiki_node_permission_unique_member_when_not_deleted",
            )
        ]

    def __str__(self):
        return f"{self.node_id} {self.member_id} {self.access}"


class WikiComment(BaseModel):
    node = models.ForeignKey(WikiNode, on_delete=models.CASCADE, related_name="+")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    parent = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True)
    body = models.TextField()
    edited_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "wiki_comments"
        ordering = ("created_at", "id")


class WikiAuditEvent(models.Model):
    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE)
    node_id = models.UUIDField()
    node_name = models.CharField(max_length=255)
    actor_id = models.UUIDField()
    action = models.CharField(max_length=32)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["workspace", "-created_at", "-id"], name="wiki_audit_workspace_time"),
            models.Index(fields=["workspace", "node_id", "-created_at", "-id"], name="wiki_audit_node_time"),
        ]


class WikiAuditDelegate(models.Model):
    workspace = models.OneToOneField("db.Workspace", on_delete=models.CASCADE)
    owner_id = models.UUIDField()
    member_id = models.UUIDField()
