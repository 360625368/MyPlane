from contextvars import ContextVar
from dataclasses import dataclass, field
import os
from typing import Any
from urllib.parse import urlsplit

import httpx


request_api_key: ContextVar[str | None] = ContextVar("plane_api_key", default=None)


@dataclass(frozen=True)
class Settings:
    base_url: str
    workspace: str
    api_key: str = field(repr=False)
    read_only: bool = False
    per_user: bool = False

    def __post_init__(self) -> None:
        url = urlsplit(self.base_url)
        if (
            url.scheme not in {"http", "https"}
            or not url.netloc
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise ValueError(
                "PLANE_BASE_URL must be an HTTP(S) instance URL without credentials/query"
            )
        if not self.per_user and not self.api_key.strip():
            raise ValueError("PLANE_API_KEY is required")
        segment(self.workspace)

    @classmethod
    def from_env(cls) -> "Settings":
        mode = os.getenv("PLANE_MCP_AUTH_MODE", "shared")
        if mode not in {"shared", "per_user", "oauth"}:
            raise ValueError("Invalid PLANE_MCP_AUTH_MODE")
        return cls(
            os.environ["PLANE_BASE_URL"].rstrip("/"),
            os.environ["PLANE_WORKSPACE_SLUG"],
            os.getenv("PLANE_API_KEY", ""),
            os.getenv("PLANE_MCP_READ_ONLY", "false").lower() == "true",
            mode != "shared",
        )


def segment(value: str) -> str:
    if not value or any(
        c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in value
    ):
        raise ValueError("Invalid path identifier; use a UUID, slug or project identifier")
    return value


class PlaneClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.transport = transport

    async def request(
        self,
        method: str,
        path: str,
        *,
        data: dict[str, Any] | None = None,
        query: dict[str, Any] | None = None,
    ) -> Any:
        if self.settings.read_only and method != "GET":
            raise ValueError("Server is in read-only mode")
        api_key = request_api_key.get() if self.settings.per_user else self.settings.api_key
        if not api_key:
            raise ValueError("A personal Plane API token is required")
        # Never follow redirects: a misconfigured proxy must not receive our key on another host.
        async with httpx.AsyncClient(
            transport=self.transport, timeout=30, follow_redirects=False
        ) as client:
            try:
                response = await client.request(
                    method,
                    f"{self.settings.base_url.rstrip('/')}/api/v1/{path}",
                    headers={"x-api-key": api_key},
                    json=data,
                    params=query,
                )
            except httpx.RequestError:
                raise ValueError(
                    "Plane API unavailable or timed out; check PLANE_BASE_URL"
                ) from None
        if not 200 <= response.status_code < 300:
            retry = response.headers.get("retry-after")
            suffix = f"; retry after {retry}" if response.status_code == 429 and retry else ""
            if response.status_code in {400, 403} and method in {"POST", "PATCH", "PUT", "DELETE"}:
                try:
                    payload = response.json()
                except ValueError:
                    payload = None
                codes = payload.get("issue_requirements") if isinstance(payload, dict) else None
                if isinstance(codes, list):
                    messages = {
                        "one_assignee_required": "请选择且只选择 1 位负责人。",
                        "acceptance_criteria_required": "顶层工作项必须填写验收标准，请写清做到什么算完。",
                        "self_acceptance_forbidden": "Accepted 要由接收方确认，负责人不能自己验收。",
                        "workspace_state_admin_required": "状态全公司共用一套，只有工作区管理员能改。",
                        "delivery_label_required": "请选一个类型标签：程序、Agent、数据、运行环境、文件。不是交付物的事不建工作项。",
                        "delivery_label_multiple": "一个工作项只装一个交付物，只能打一个类型标签。",
                        "delivery_module_required": "请把工作项挂到所属模块（工段或产线）下。",
                    }
                    lead = payload.get("module_lead_name")
                    if isinstance(lead, list) and lead:
                        lead = lead[0]
                    if isinstance(lead, str):
                        messages["delivery_module_lead_required"] = f"只有该模块负责人可以新建交付物，请联系 {lead}。"
                    message = "".join(messages.get(code, "") for code in codes if isinstance(code, str))
                    if message:
                        raise ValueError(message)
            if response.status_code == 400 and method == "PATCH" and data and "edits" in data:
                try:
                    payload = response.json()
                except ValueError:
                    payload = None
                error = payload.get("wiki_patch_error") if isinstance(payload, dict) else None
                if isinstance(error, dict):
                    index, reason = error.get("index"), error.get("reason")
                    messages = {
                        "original_not_found": "original not found",
                        "original_repeated": "original occurs more than once",
                        "source_html": "could not parse source HTML",
                        "replacement_html": "could not parse replacement HTML",
                        "source_structure": "source HTML and editor block structure differ",
                        "empty_edits": "supply a non-empty edits array",
                        "empty_original": "original must be a non-empty string",
                        "invalid_replacement": "replacement must be non-empty and at most 10 MB",
                        "partial_block": "original must match the full text or exact HTML of complete blocks",
                        "overlap": "edit overlaps another edit",
                        "result_html": "resulting HTML failed validation",
                    }
                    message = messages.get(reason) if isinstance(reason, str) else None
                    if message and type(index) is int and 1 <= index <= len(data["edits"]):
                        suffix = f": Edit {index}: {message}"
                    elif message and index is None and reason in ("empty_edits", "result_html"):
                        suffix = f": {message}"
            # Do not echo upstream bodies; they can include credentials or proxy diagnostics.
            raise ValueError(f"Plane API HTTP {response.status_code}{suffix}")
        if response.status_code == 204 or not response.content:
            return {"success": True}
        try:
            return response.json()
        except ValueError:
            raise ValueError(
                "Plane API returned non-JSON; check instance URL and reverse proxy"
            ) from None
