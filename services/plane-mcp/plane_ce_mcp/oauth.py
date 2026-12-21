"""OAuth resource server using RFC 7662 introspection and RFC 9728 discovery."""

import json
import os
import re
import time
from urllib.parse import urlsplit

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .client import request_api_key


def https_url(name: str) -> str:
    value = os.environ[name]
    url = urlsplit(value)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
        or re.search(r'[\s"\\]', value)
    ):
        raise ValueError(f"{name} must be an HTTPS URL without credentials, query or fragment")
    return value


class OAuthAuth:
    def __init__(self, app: ASGIApp, transport: httpx.AsyncBaseTransport | None = None):
        self.app = app
        self.transport = transport
        self.resource = https_url("PLANE_MCP_OAUTH_RESOURCE")
        self.issuer = https_url("PLANE_MCP_OAUTH_ISSUER")
        self.endpoint = https_url("PLANE_MCP_OAUTH_INTROSPECTION_URL")
        self.auth = (
            os.environ["PLANE_MCP_OAUTH_CLIENT_ID"],
            os.environ["PLANE_MCP_OAUTH_CLIENT_SECRET"],
        )
        if not all(self.auth):
            raise ValueError("Missing OAuth introspection credentials")
        url = urlsplit(self.resource)
        if url.path != "/mcp":
            raise ValueError("PLANE_MCP_OAUTH_RESOURCE must end in /mcp")
        self.discovery = "/.well-known/oauth-protected-resource/mcp"
        self.challenge = (
            f'Bearer resource_metadata="https://{url.netloc}{self.discovery}", scope="mcp"'
        )
        try:
            self.keys = json.loads(os.environ["PLANE_MCP_OAUTH_SUBJECT_KEYS"])
        except ValueError:
            raise ValueError("Invalid OAuth subject mapping") from None
        if (
            not isinstance(self.keys, dict)
            or not self.keys
            or not all(
                sub and isinstance(key, str) and key.startswith("plane_api_")
                for sub, key in self.keys.items()
            )
        ):
            raise ValueError("Invalid OAuth subject mapping")

    async def introspect(self, token: str) -> dict:
        async with httpx.AsyncClient(
            transport=self.transport, timeout=10, follow_redirects=False
        ) as client:
            response = await client.post(
                self.endpoint,
                auth=self.auth,
                data={"token": token, "token_type_hint": "access_token"},
            )
            response.raise_for_status()
            result = response.json()
            if not isinstance(result, dict):
                raise ValueError("Invalid introspection response")
            return result

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["path"] == self.discovery and scope["method"] in ("GET", "HEAD"):
            await JSONResponse(
                {
                    "resource": self.resource,
                    "authorization_servers": [self.issuer],
                    "scopes_supported": ["mcp"],
                    "bearer_methods_supported": ["header"],
                }
            )(scope, receive, send)
            return
        headers = Request(scope).headers.getlist("authorization")
        match = (
            re.fullmatch(r"(?i:Bearer) +([a-zA-Z0-9._~+/-]+=*)", headers[0])
            if len(headers) == 1
            else None
        )
        claims = {}
        if match:
            try:
                claims = await self.introspect(match[1])
            except (httpx.HTTPError, ValueError):
                await JSONResponse({"error": "Authorization server unavailable"}, 503)(
                    scope, receive, send
                )
                return
        audience = claims.get("aud")
        sub = claims.get("sub")
        if (
            claims.get("active") is not True
            or claims.get("iss") != self.issuer
            or self.resource not in (audience if isinstance(audience, list) else [audience])
            or not isinstance(sub, str)
            or type(claims.get("exp")) is not int
            or claims["exp"] <= time.time()
            or str(claims.get("token_type", "Bearer")).lower() != "bearer"
        ):
            challenge = self.challenge + (', error="invalid_token"' if headers else "")
            await JSONResponse(
                {"error": "Unauthorized"}, 401, headers={"WWW-Authenticate": challenge}
            )(scope, receive, send)
            return
        scopes = claims.get("scope")
        if not isinstance(scopes, str) or "mcp" not in scopes.split():
            await JSONResponse(
                {"error": "insufficient_scope"},
                403,
                headers={"WWW-Authenticate": self.challenge + ', error="insufficient_scope"'},
            )(scope, receive, send)
            return
        if sub not in self.keys:
            await JSONResponse({"error": "Plane account not linked"}, 403)(scope, receive, send)
            return
        context = request_api_key.set(self.keys[sub])
        try:
            await self.app(scope, receive, send)
        finally:
            request_api_key.reset(context)
