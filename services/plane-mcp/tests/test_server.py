import asyncio
import json
from uuid import UUID

import httpx
import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from plane_ce_mcp.client import PlaneClient, Settings
from plane_ce_mcp.server import create_server
from plane_ce_mcp.__main__ import BearerAuth

PROJECT = UUID("11111111-1111-4111-8111-111111111111")
ITEM = UUID("22222222-2222-4222-8222-222222222222")


def make_client(handler, read_only=False):
    return PlaneClient(
        Settings("https://plane.test", "team", "secret", read_only), httpx.MockTransport(handler)
    )


def test_protocol_and_api_mapping():
    requests = []

    def handler(request):
        requests.append(request)
        assert request.headers["x-api-key"] == "secret"
        return httpx.Response(200, json={"results": [], "next_cursor": "next"})

    async def run():
        server = create_server(make_client(handler))
        async with create_connected_server_and_client_session(server._mcp_server) as session:
            tools = (await session.list_tools()).tools
            assert len(tools) == 32
            assert next(t for t in tools if t.name == "delete_resource").annotations.destructiveHint
            result = await session.call_tool(
                "list_resources",
                {
                    "resource": "comment",
                    "project_id": str(PROJECT),
                    "work_item_id": str(ITEM),
                    "query": {"cursor": "abc"},
                },
            )
            assert not result.isError
            assert "next_cursor" in result.content[0].text
            invalid = await session.call_tool(
                "get_resource", {"resource": "state", "item_id": str(ITEM)}
            )
            assert invalid.isError
            invalid_id = await session.call_tool(
                "get_resource", {"resource": "project", "item_id": "../escape"}
            )
            assert invalid_id.isError
        assert len(requests) == 1
        assert (
            requests[0].url.path
            == f"/api/v1/workspaces/team/projects/{PROJECT}/work-items/{ITEM}/comments/"
        )
        assert requests[0].url.params["cursor"] == "abc"

    asyncio.run(run())


def test_write_delete_and_read_only():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(204)

    async def run():
        server = create_server(make_client(handler))
        await server.call_tool(
            "create_resource",
            {"resource": "work_item", "project_id": str(PROJECT), "data": {"name": "Task"}},
        )
        await server.call_tool(
            "update_resource",
            {
                "resource": "label",
                "project_id": str(PROJECT),
                "item_id": str(ITEM),
                "data": {"name": "Label"},
            },
        )
        with pytest.raises(Exception, match="confirmed"):
            await server.call_tool(
                "delete_resource",
                {"resource": "project", "item_id": str(PROJECT), "confirmed": False},
            )
        await server.call_tool(
            "delete_resource", {"resource": "project", "item_id": str(PROJECT), "confirmed": True}
        )
        assert [r.method for r in requests] == ["POST", "PATCH", "DELETE"]
        read_client = make_client(handler, read_only=True)
        read_server = create_server(read_client)
        assert len(await read_server.list_tools()) == 14
        with pytest.raises(ValueError, match="read-only"):
            await read_client.request("POST", "projects/", data={})

    asyncio.run(run())


@pytest.mark.parametrize("status", [301, 401, 403, 404, 429, 500])
def test_upstream_errors_do_not_leak_secrets(status):
    async def run():
        client = make_client(
            lambda r: httpx.Response(
                status, text="secret diagnostics", headers={"Location": "https://evil.test"}
            )
        )
        with pytest.raises(ValueError, match=f"HTTP {status}") as exc:
            await client.request("GET", "users/me/")
        assert "secret" not in str(exc.value)

    asyncio.run(run())


def test_settings_validation():
    for url in [
        "file:///tmp/key",
        "https://user:secret@plane.test",
        "https://plane.test?key=secret",
    ]:
        with pytest.raises(ValueError):
            Settings(url, "team", "key")
    with pytest.raises(ValueError):
        Settings("https://plane.test", "../other", "key")
    assert "secret" not in repr(Settings("https://plane.test", "team", "secret"))


def test_http_auth_all_requests():
    async def run():
        async def app(scope, receive, send):
            from starlette.responses import JSONResponse

            await JSONResponse({"ok": True})(scope, receive, send)

        token = "a" * 32
        with pytest.raises(ValueError):
            BearerAuth(app, "short")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=BearerAuth(app, token)), base_url="http://localhost"
        ) as client:
            for method in ["GET", "POST", "DELETE"]:
                assert (await client.request(method, "/mcp")).status_code == 401
                assert (
                    await client.request(
                        method, "/mcp", headers={"Authorization": f"Bearer {token}"}
                    )
                ).status_code == 200

    asyncio.run(run())


def test_wiki_tools_protocol_and_content():
    requests = []
    body = {
        "id": str(ITEM),
        "name": "部署说明",
        "description_html": "<h1>部署</h1><p>中文内容</p>",
        "description_json": {"type": "doc", "content": []},
    }

    def handler(request):
        requests.append(request)
        if request.url.path.endswith(f"/{ITEM}/"):
            return httpx.Response(200, json=body)
        return httpx.Response(
            200, json=[{"id": str(ITEM), "name": "部署说明", "parent_id": str(PROJECT)}]
        )

    async def run():
        server = create_server(make_client(handler, read_only=True))
        async with create_connected_server_and_client_session(server._mcp_server) as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            for name in ["list_wiki_nodes", "get_wiki_node", "search_wiki"]:
                assert tools[name].annotations.readOnlyHint
            assert not (await session.call_tool("list_wiki_nodes", {"archived": True})).isError
            result = await session.call_tool("get_wiki_node", {"node_id": str(ITEM)})
            assert not result.isError
            assert "中文内容" in result.content[0].text
            assert "description_json" in result.content[0].text
            assert not (await session.call_tool("search_wiki", {"query": " 部署 "})).isError
            assert (await session.call_tool("get_wiki_node", {"node_id": "../escape"})).isError
            assert (await session.call_tool("search_wiki", {"query": " "})).isError
        assert len(requests) == 3
        assert requests[0].url.path == "/api/v1/workspaces/team/wiki/nodes/"
        assert requests[0].url.params["archived"] == "1"
        assert requests[1].url.path == f"/api/v1/workspaces/team/wiki/nodes/{ITEM}/"
        assert requests[2].url.path == "/api/v1/workspaces/team/wiki/search/"
        assert requests[2].url.params["q"] == "部署"

    asyncio.run(run())


def test_personal_keys_are_isolated_and_never_fall_back():
    from plane_ce_mcp.client import request_api_key

    async def run():
        keys = []
        client = PlaneClient(
            Settings("https://plane.test", "team", "shared-secret", per_user=True),
            httpx.MockTransport(
                lambda r: (keys.append(r.headers["x-api-key"]) or httpx.Response(200, json={}))
            ),
        )

        async def call(key):
            context = request_api_key.set(key)
            try:
                await asyncio.sleep(0)
                await client.request("GET", "users/me/")
            finally:
                request_api_key.reset(context)

        await asyncio.gather(call("plane_api_alice"), call("plane_api_bob"))
        assert set(keys) == {"plane_api_alice", "plane_api_bob"}
        with pytest.raises(ValueError, match="personal Plane"):
            await client.request("GET", "users/me/")

    asyncio.run(run())


@pytest.mark.parametrize("tool,method", [("create_resource", "POST"), ("update_resource", "PATCH")])
@pytest.mark.parametrize(
    "code,expected",
    [
        ("one_assignee_required", "请选择且只选择 1 位负责人。"),
        ("acceptance_criteria_required", "顶层工作项必须填写验收标准"),
    ],
)
def test_mcp_work_item_requirements_are_reported_in_chinese(tool, method, code, expected):
    def handler(request):
        assert request.method == method
        assert "/work-items/" in request.url.path
        return httpx.Response(400, json={"issue_requirements": [code]})

    async def run():
        server = create_server(make_client(handler))
        args = {"resource": "work_item", "project_id": str(PROJECT), "data": {"name": "Task"}}
        if method == "PATCH":
            args["item_id"] = str(ITEM)
        with pytest.raises(Exception, match=expected):
            await server.call_tool(tool, args)

    asyncio.run(run())

@pytest.mark.parametrize("child", [False, True], ids=["top-level", "child"])
def test_mcp_forwards_valid_work_item_fields(child):
    data = {"name": "Task", "assignees": [str(ITEM)], "labels": [str(ITEM)], "module_ids": [str(PROJECT)]}
    data.update({"parent": str(ITEM)} if child else {"acceptance_criteria": "导出文件包含全部可见行。"})

    def handler(request):
        assert json.loads(request.content) == data
        return httpx.Response(201, json={"id": str(ITEM), **data})

    async def run():
        server = create_server(make_client(handler))
        async with create_connected_server_and_client_session(server._mcp_server) as session:
            result = await session.call_tool(
                "create_resource", {"resource": "work_item", "project_id": str(PROJECT), "data": data}
            )
            assert not result.isError

    asyncio.run(run())

@pytest.mark.parametrize(
    "code,expected",
    [
        ("delivery_label_required", "请选一个类型标签：程序、Agent、数据、运行环境、文件。不是交付物的事不建工作项。"),
        ("delivery_label_multiple", "一个工作项只装一个交付物，只能打一个类型标签。"),
        ("delivery_module_required", "请把工作项挂到所属模块（工段或产线）下。"),
        ("delivery_module_lead_required", "只有该模块负责人可以新建交付物，请联系 王负责人。"),
    ],
)
def test_mcp_delivery_creation_propagates_validation(code, expected):
    def handler(request):
        assert request.method == "POST"
        assert request.url.path.endswith("/work-items/")
        return httpx.Response(400, json={"issue_requirements": [code], "module_lead_name": ["王负责人"]})

    async def run():
        server = create_server(make_client(handler))
        async with create_connected_server_and_client_session(server._mcp_server) as session:
            result = await session.call_tool(
                "create_resource", {"resource": "work_item", "project_id": str(PROJECT), "data": {"name": "Task"}}
            )
            assert result.isError
            assert any(expected in block.text for block in result.content)

    asyncio.run(run())


@pytest.mark.parametrize(
    "tool,resource,status,code,message",
    [
        ("update_resource", "work_item", 400, "self_acceptance_forbidden", "Accepted 要由接收方确认，负责人不能自己验收。"),
        ("create_resource", "state", 403, "workspace_state_admin_required", "状态全公司共用一套，只有工作区管理员能改。"),
        ("update_resource", "state", 403, "workspace_state_admin_required", "状态全公司共用一套，只有工作区管理员能改。"),
        ("delete_resource", "state", 403, "workspace_state_admin_required", "状态全公司共用一套，只有工作区管理员能改。"),
    ],
)
def test_mcp_propagates_workflow_permission_errors(tool, resource, status, code, message):
    def handler(request):
        expected = {"create_resource": "POST", "update_resource": "PATCH", "delete_resource": "DELETE"}
        assert request.method == expected[tool]
        return httpx.Response(status, json={"issue_requirements": [code]})

    async def run():
        server = create_server(make_client(handler))
        args = {"resource": resource, "project_id": str(PROJECT)}
        if tool != "create_resource":
            args["item_id"] = str(ITEM)
        if tool == "delete_resource":
            args["confirmed"] = True
        else:
            args["data"] = {"name": "Changed"}
        with pytest.raises(Exception, match=message):
            await server.call_tool(tool, args)

    asyncio.run(run())
