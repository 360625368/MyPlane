import asyncio

import httpx
from starlette.responses import Response

from plane_ce_mcp.__main__ import BearerAuth, QueryTokenAuth


def test_mcp_query_token():
    async def app(scope, receive, send):
        assert scope["query_string"] == b"v=1"
        await Response(status_code=200)(scope, receive, send)

    async def run():
        token = "a" * 32 + "+="
        transport = httpx.ASGITransport(app=QueryTokenAuth(BearerAuth(app, token)))
        async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
            for method in ("GET", "POST", "DELETE"):
                response = await client.request(method, "/mcp", params={"token": token, "v": 1})
                assert response.status_code == 200
                assert "no-store" in response.headers["cache-control"]
            assert (await client.get("/mcp?token=wrong")).status_code == 401
            assert (await client.get("/other", params={"token": token})).status_code == 401
            for query in ("token=", "token=a&%74oken=b", "token=x%0A"):
                assert (await client.get("/mcp?" + query)).status_code == 400
            headers = {"authorization": "Bearer " + token}
            assert (await client.get("/mcp?token=x", headers=headers)).status_code == 400
            assert (await client.get("/mcp?v=1", headers=headers)).status_code == 200

    asyncio.run(run())


def test_personal_query_token(monkeypatch):
    from plane_ce_mcp.__main__ import PersonalTokenAuth
    from plane_ce_mcp.client import Settings, request_api_key

    token = "plane_api_test"

    async def verify(self, url, headers):
        assert url == "https://plane.test/api/v1/users/me/"
        assert headers == {"X-Api-Key": token}
        return httpx.Response(200)

    async def app(scope, receive, send):
        assert request_api_key.get() == token
        assert scope["query_string"] == b""
        await Response(status_code=200)(scope, receive, send)

    async def run():
        settings = Settings("https://plane.test", "team", "", per_user=True)
        auth = QueryTokenAuth(PersonalTokenAuth(app, settings))
        monkeypatch.setattr(httpx.AsyncClient, "get", verify)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=auth)) as client:
            response = await client.request("GET", "https://test/mcp", params={"token": token})
            assert response.status_code == 200
            assert request_api_key.get() is None

    asyncio.run(run())
