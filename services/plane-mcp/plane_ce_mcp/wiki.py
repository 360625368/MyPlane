"""Wiki write tools and supporting reads for history, permissions and review."""

from typing import Any, Literal
from uuid import UUID

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from .client import PlaneClient


class WikiBlockEdit(BaseModel):
    original: str
    replacement: str


def register_wiki_tools(server: FastMCP, client: PlaneClient, workspace: str) -> None:
    def node_path(node_id: UUID) -> str:
        return f"{workspace}wiki/nodes/{node_id}/"

    read = ToolAnnotations(readOnlyHint=True)
    write = ToolAnnotations(readOnlyHint=False, destructiveHint=True)
    create = ToolAnnotations(readOnlyHint=False, destructiveHint=False)

    @server.tool(annotations=read)
    async def list_wiki_audit_log(node_id: UUID | None = None, page: int = 1) -> Any:
        """Read 20 audit events per page as workspace owner or an authorized delegate."""
        query: dict[str, Any] = {"page": page}
        if node_id is not None:
            query["node_id"] = str(node_id)
        return await client.request("GET", f"{workspace}wiki/audit/", query=query)

    @server.tool(annotations=read)
    async def list_wiki_trash() -> Any:
        """List the token owner's deleted Wiki nodes. Restore parents before children."""
        return await client.request("GET", f"{workspace}wiki/trash/")

    @server.tool(annotations=read)
    async def list_wiki_versions(node_id: UUID) -> Any:
        """Read document history, including version UUIDs and content for restoration."""
        return await client.request("GET", node_path(node_id) + "versions/")

    @server.tool(annotations=read)
    async def get_wiki_access(node_id: UUID) -> Any:
        """Read explicit and effective member access; only the node creator can inspect it."""
        return await client.request("GET", node_path(node_id) + "access/")

    @server.tool(annotations=read)
    async def list_wiki_changes(node_id: UUID, include_content: bool = False, page: int = 1) -> Any:
        """List up to three change summaries, including author IDs. Follow next_page for more.
        Set include_content=true for the full list with bodies, review flags and merge plans.
        """
        return await client.request(
            "GET",
            node_path(node_id) + "changes/",
            query=None if include_content else {"include_content": "false", "page": page},
        )

    if client.settings.read_only:
        return

    @server.tool(annotations=write)
    async def permanently_delete_wiki_node(node_id: UUID, confirmed: bool = False) -> Any:
        """Permanently delete a trashed Wiki node. Requires workspace ownership and confirmation."""
        if not confirmed:
            raise ValueError("Confirm permanent deletion first")
        return await client.request("DELETE", f"{workspace}wiki/trash/{node_id}/")

    @server.tool(annotations=create)
    async def create_wiki_node(
        parent_id: UUID,
        name: str,
        node_type: Literal["folder", "file"],
        sort_order: float | None = None,
    ) -> Any:
        """Create a Wiki directory or empty document. Use update_wiki_content to fill a document."""
        if not name.strip() or len(name.strip()) > 255:
            raise ValueError("name must contain 1 to 255 characters")
        data: dict[str, Any] = {
            "parent_id": str(parent_id),
            "name": name.strip(),
            "node_type": node_type,
        }
        if sort_order is not None:
            data["sort_order"] = sort_order
        return await client.request("POST", f"{workspace}wiki/nodes/", data=data)

    @server.tool(annotations=write)
    async def update_wiki_node(
        node_id: UUID,
        name: str | None = None,
        parent_id: UUID | None = None,
        sort_order: float | None = None,
        logo_props: dict[str, Any] | None = None,
        color: str | None = None,
        view_props: dict[str, Any] | None = None,
    ) -> Any:
        """Rename, move, reorder or change icon/color/view properties. Creator only.
        Color/view properties apply only to unlocked, unarchived files per backend rules.
        """
        data = {
            k: v
            for k, v in {
                "name": name,
                "parent_id": str(parent_id) if parent_id else None,
                "sort_order": sort_order,
                "logo_props": logo_props,
                "color": color,
                "view_props": view_props,
            }.items()
            if v is not None
        }
        if not data:
            raise ValueError("At least one field is required")
        return await client.request("PATCH", node_path(node_id), data=data)

    @server.tool(annotations=write)
    async def update_wiki_content(
        node_id: UUID,
        description_html: str,
        description_json: dict[str, Any] | list[Any],
        base_html: str,
    ) -> Any:
        """Publish a complete document body as creator. First read current HTML and pass it as
        base_html to detect stale edits (409). Keep HTML and editor JSON consistent. Editable
        non-creators and anyone editing a critical file must use change requests. Locked/archived files cannot be published.
        """
        return await client.request(
            "PATCH",
            node_path(node_id) + "description/",
            data={
                "description_html": description_html,
                "description_json": description_json,
                "base_html": base_html,
            },
        )

    @server.tool(annotations=write)
    async def patch_wiki_content(
        node_id: UUID, base_version: str, edits: list[WikiBlockEdit]
    ) -> Any:
        """Publish block edits as the file creator. Copy base_version from get_wiki_node.
        A stale version returns 409. Critical files still require a change request.
        See patch_wiki_change for edit syntax.
        """
        return await client.request(
            "PATCH",
            node_path(node_id) + "description/",
            data={"base_version": base_version, "edits": [edit.model_dump() for edit in edits]},
        )

    @server.tool(annotations=create)
    async def duplicate_wiki_node(node_id: UUID, parent_id: UUID | None = None) -> Any:
        """Copy a visible document into an editable directory; defaults to its current parent."""
        return await client.request(
            "POST",
            node_path(node_id) + "duplicate/",
            data={"parent_id": str(parent_id)} if parent_id else {},
        )

    @server.tool(annotations=write)
    async def set_wiki_state(
        node_id: UUID, is_locked: bool | None = None, archived: bool | None = None
    ) -> Any:
        """Lock/unlock a document or archive/unarchive a node. Creator only."""
        data = {
            k: v for k, v in {"is_locked": is_locked, "archived": archived}.items() if v is not None
        }
        if not data:
            raise ValueError("is_locked or archived is required")
        return await client.request("POST", node_path(node_id) + "state/", data=data)

    @server.tool(annotations=write)
    async def delete_wiki_node(node_id: UUID, confirmed: bool) -> Any:
        """Move a node and its descendants to trash. Creator only; folders containing nodes
        owned by other creators cannot be deleted. Require user confirmation before confirmed=true.
        """
        if not confirmed:
            raise ValueError("Deletion requires confirmed=true")
        return await client.request("DELETE", node_path(node_id))

    @server.tool(annotations=write)
    async def restore_wiki_node(node_id: UUID) -> Any:
        """Restore a node from your trash, or any trash as workspace owner. Restore its parent first."""
        return await client.request("POST", node_path(node_id) + "restore/", data={})

    @server.tool(annotations=write)
    async def restore_wiki_version(node_id: UUID, version_id: UUID) -> Any:
        """Replace current document content with a history version. Creator only; inspect
        list_wiki_versions first. Critical documents require an approved change request.
        """
        return await client.request(
            "POST", node_path(node_id) + "versions/", data={"version_id": str(version_id)}
        )

    @server.tool(annotations=write)
    async def set_wiki_access(
        node_id: UUID, member_id: UUID, access: Literal["invisible", "visible", "editable"] | None
    ) -> Any:
        """Set another member's explicit node permission as creator. null removes the override
        and restores inherited access. An ancestor folder creator cannot be set to invisible.
        """
        return await client.request(
            "PUT",
            node_path(node_id) + "access/",
            data={"member_id": str(member_id), "access": access},
        )

    @server.tool(annotations=create)
    async def create_wiki_change(node_id: UUID, include_content: bool = False) -> Any:
        """Start/reuse a change-request draft. Editors can propose changes and direct publishers
        must use a change request for critical files. Update the draft and submit it for review.
        Set include_content=true for the body and merge plan.
        """
        return await client.request(
            "POST", node_path(node_id) + "changes/", data={"include_content": include_content}
        )

    @server.tool(annotations=write)
    async def update_wiki_change(
        node_id: UUID,
        change_id: UUID,
        description_html: str,
        description_json: dict[str, Any] | list[Any],
    ) -> Any:
        """Save full HTML and editor JSON in your draft/returned change request."""
        return await client.request(
            "PATCH",
            node_path(node_id) + f"changes/{change_id}/",
            data={"description_html": description_html, "description_json": description_json},
        )

    @server.tool(annotations=write)
    async def patch_wiki_change(node_id: UUID, change_id: UUID, edits: list[WikiBlockEdit]) -> Any:
        """Edit your draft or returned change request. Each original must occur exactly once.
        Use the full plain text of a top-level block or exact HTML spanning complete blocks.
        Replacements accept plain text or HTML paragraphs, headings, lists and tables.
        To edit a single table row, use its full plain text (or tab-separated cells) as
        original and supply one or more HTML <tr> elements. The first replaces the original
        row and must preserve its cell types and spans. Additional rows are inserted after
        it in order. Row deletion is unsupported. To insert
        after a block, use its exact HTML as original and start replacement with that same
        HTML followed by the new blocks. All edits apply to the same snapshot and must
        be disjoint. If any edit fails, the draft is unchanged.
        """
        return await client.request(
            "PATCH",
            node_path(node_id) + f"changes/{change_id}/",
            data={"edits": [edit.model_dump() for edit in edits], "include_content": False},
        )

    @server.tool(annotations=write)
    async def act_on_wiki_change(
        node_id: UUID,
        change_id: UUID,
        action: Literal["submit", "withdraw", "close", "return", "merge"],
        comment: str | None = None,
        resolutions: list[dict[str, Any]] | None = None,
        description_html: str | None = None,
        description_json: dict[str, Any] | list[Any] | None = None,
        approval_basis: str | None = None,
        include_content: bool = False,
    ) -> Any:
        """Submit/withdraw/close a request, or return/merge it as document creator. return requires
        a comment; close rejects/closes it. For conflicts, use list_wiki_changes with include_content=true
        and pass resolutions from its merge_plan based on the user’s choices.
        Optional merged HTML and JSON must be supplied together. For critical files,
        merge records an approval. Review the frozen proposal and pass its approval_basis
        from the full list once another reviewer has voted.
        Set include_content=true for the body and merge plan.
        """
        if action == "return" and not (comment or "").strip():
            raise ValueError("Returning a request requires a comment")
        if (description_html is None) != (description_json is None):
            raise ValueError("description_html and description_json must be supplied together")
        data = {
            k: v
            for k, v in {
                "action": action,
                "include_content": include_content,
                "approval_basis": approval_basis,
                "comment": comment,
                "resolutions": resolutions,
                "description_html": description_html,
                "description_json": description_json,
            }.items()
            if v is not None
        }
        return await client.request("POST", node_path(node_id) + f"changes/{change_id}/", data=data)
