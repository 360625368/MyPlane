import asyncio
import time

import httpx
import pytest
from starlette.responses import JSONResponse

from plane_ce_mcp.client import Settings, request_api_key
from plane_ce_mcp.oauth import OAuthAuth


@pytest.mark.parametrize(
    "changes,status",
    [
        ({}, 200),
        ({"active": False}, 401),
        ({"iss": "other"}, 401),
        ({"aud": "other"}, 401),
        ({"exp": 0}, 401),
        ({"scope": "other"}, 403),
        ({"sub": "unknown"}, 403),
        ({"token_type": "refresh_token"}, 401),
        (None, 503),
    ],
)
def test_oauth(monkeypatch, changes, status):
    resource = "https://plane.test/mcp"
    issuer = "https://issuer.test"
    monkeypatch.setenv("PLANE_MCP_AUTH_MODE", "oauth")
    monkeypatch.setenv("PLANE_BASE_URL", "https://plane.test")
    monkeypatch.setenv("PLANE_WORKSPACE_SLUG", "test")
    for name, value in dict(
        RESOURCE=resource,
        ISSUER=issuer,
        INTROSPECTION_URL=issuer + "/check",
        CLIENT_ID="test",
        CLIENT_SECRET="dummy",
        SUBJECT_KEYS='{"alice":"plane_api_test"}',
    ).items():
        monkeypatch.setenv("PLANE_MCP_OAUTH_" + name, value)
    assert Settings.from_env().per_user

    async def app(scope, receive, send):
        assert request_api_key.get() == "plane_api_test"
        await JSONResponse({})(scope, receive, send)

    def handler(request):
        assert request.url == issuer + "/check" and b"token=sample&" in request.content
        if changes is None:
            return httpx.Response(500)
        claims = dict(
            active=True,
            iss=issuer,
            aud=[resource],
            exp=int(time.time()) + 60,
            sub="alice",
            scope="mcp",
        )
        return httpx.Response(200, json={**claims, **changes})

    async def run():
        auth = OAuthAuth(app, httpx.MockTransport(handler))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=auth), base_url="https://plane.test"
        ) as client:
            resp = await client.post("/mcp")
            assert resp.status_code == 401
            path = "/.well-known/oauth-protected-resource/mcp"
            assert path in resp.headers["www-authenticate"]
            assert (await client.get(path)).json()["authorization_servers"] == [issuer]
            resp = await client.post("/mcp", headers={"Authorization": "Bearer sample"})
            assert resp.status_code == status
            assert request_api_key.get() is None

    asyncio.run(run())
