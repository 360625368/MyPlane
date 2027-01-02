# Plane CE MCP

针对本仓库 Community Edition `/api/v1/` 实现的独立 MCP 服务，不依赖商业版 OAuth、数据库或 Redis。参考官方 Plane MCP 的工具设计，使用 MCP Python SDK 自行实现，未复制官方代码。

## 本地运行（推荐）

需要 uv 和 Python 3.12+。在本目录运行：

```sh
uv sync --frozen
cp .env.example .env
# 编辑 .env，填写你的 Plane 地址、工作空间 slug 和 API Token
uv run --env-file .env plane-ce-mcp stdio
```

Plane 地址是实例根地址（如 http://localhost:8000 或 https://plane.example.com），不要附加 `/api/v1`。工作空间 slug 是网页 URL 中的工作空间路径段。API Token 在 Plane 个人设置中创建，权限沿用所属用户。stdio 模式无需 HTTP 密钥。

支持通用 mcpServers JSON 的客户端配置示例（将目录改为实际绝对路径）：

```json
{
  "mcpServers": {
    "plane-ce": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/Users/usmart/CursorProjects/Plane/services/plane-mcp",
        "--env-file",
        "/Users/usmart/CursorProjects/Plane/services/plane-mcp/.env",
        "plane-ce-mcp",
        "stdio"
      ]
    }
  }
}
```

客户端必须能找到 uv；否则把 command 改为 `command -v uv` 返回的绝对路径。密钥仅放本地 .env，该文件已忽略，不要提交。

## HTTP / Docker

远端 Plane 实例的根地址为 `https://plane.cashstory.cloud`。在 MCP 的 `.env` 中填写以下配置，无需附加 `/api/v1`。

```dotenv
PLANE_BASE_URL=https://plane.cashstory.cloud
```

HTTP 支持 shared、per_user 和 oauth 三种鉴权模式。线上使用 `PLANE_MCP_AUTH_MODE=per_user`，按每个连接者的个人 Plane Token 执行操作，参见下方「多用户 HTTP 接入」。

以下为 `PLANE_MCP_AUTH_MODE=shared` 的共享账号部署方式，该模式使用独立 Bearer 连接密钥，所有连接共用配置的 Plane 身份和工作空间。

```sh
# 生成连接密钥，填入 .env 中 PLANE_MCP_HTTP_TOKEN（至少32字符）
openssl rand -hex 32
uv run --env-file .env plane-ce-mcp http --host 127.0.0.1 --port 8211
# 或在本目录运行
 docker compose up -d --build
```

连接地址 `http://localhost:8211/mcp`，每次请求需带 `Authorization: Bearer <PLANE_MCP_HTTP_TOKEN>`。支持自定义 headers 的远程 MCP 客户端示例：

```json
{
  "mcpServers": {
    "plane-ce": {
      "url": "http://localhost:8211/mcp",
      "headers": { "Authorization": "Bearer <你的MCP连接密钥>" }
    }
  }
}
```

Docker 默认只映射宿主机回环地址。容器访问宿主机 Plane 使用 `http://host.docker.internal:<实际端口>`，访问其他容器则配置可达的实例地址/网络。外部连接时通过 HTTPS 反向代理转发，并保留 Authorization 头。无需改动现有 Plane Compose。

## 工具

| 工具                        | 功能                                                     |
| --------------------------- | -------------------------------------------------------- |
| list_resources              | 项目、工作项、评论、链接、周期、模块、状态、标签分页列表 |
| get_resource                | 按 UUID 读取上述资源                                     |
| create_resource             | 创建资源，data 接受社区版 REST 字段                      |
| update_resource             | PATCH 更新资源                                           |
| delete_resource             | 永久删除，要求 confirmed=true                            |
| current_user                | 验证 Plane Token，读取当前用户                           |
| list_members                | 工作空间或项目成员                                       |
| search_work_items           | 工作空间内搜索工作项                                     |
| get_work_item_by_identifier | 按项目标识和序号查询，如 WEB-42                          |
| list_wiki_nodes             | 列出可见 Wiki 目录和文件，包含父节点关系                 |
| search_wiki                 | 搜索可见 Wiki 标题和正文，最多 50 条                     |
| get_wiki_node               | 按节点 UUID 读取完整 HTML 和 JSON 正文                   |

resource 取值：project、work_item、comment、link、cycle、module、state、label。除 project 外要求 project_id；评论和链接额外要求 work_item_id。路径中的 ID 使用 UUID。list_resources 的 query 原样传递 CE 支持的过滤和分页参数；每次只取一页并保留原始分页结果，不自动遍历整个工作空间。

创建示例：`create_resource(resource="work_item", project_id="<UUID>", data={"name":"修复登录", "assignees":["<成员 UUID>"], "labels":["<类型标签 UUID>"], "module_ids":["<模块 UUID>"], "acceptance_criteria":"使用有效账号登录后进入工作台。", "priority":"high"})`。每个工作项须有且仅有一个负责人，选择一个类型标签（程序、Agent、数据、运行环境、文件），并关联本项目的模块。顶层项由所选模块负责人创建，子项按父项模块的负责人校验，未指定模块时继承父项模块。顶层工作项须填写纯文本 `acceptance_criteria`，子工作项通过 `parent` 指定父项，可省略验收标准。使用 `get_resource(resource="work_item", ...)` 读取该字段。评论使用 `comment_html`。

`PLANE_MCP_READ_ONLY=true` 隐藏所有写工具，并在 HTTP 客户端层拒绝写请求。删除确认标志是客户端交互约定，不是独立授权边界。上游报错返回 HTTP 状态码，429 保留 Retry-After，不输出密钥或上游原始错误页，也不自动重试写操作。

范围限于上表；暂不包含附件上传、周期/模块工作项关联、Intake、非 Wiki 归档、活动记录，也不宣称与官方 Cloud 工具兼容。实际功能受本仓库 CE API 和用户权限限制，不提供 Cloud 专有 PQL 或商业版功能。

## 自定义 Wiki 读写

需要同时部署本次更新后的 Plane API 和 MCP 服务。官方原版 Plane 不提供这里新增的 Wiki Token API，仅更新 MCP 镜像不能读取 Wiki。后端新增接口：

- `GET /api/v1/workspaces/{slug}/wiki/nodes/`
- `GET /api/v1/workspaces/{slug}/wiki/nodes/{node_id}/`
- `GET /api/v1/workspaces/{slug}/wiki/search/?q=关键字`

使用现有 x-api-key 鉴权和 API Token 限流；保留 Wiki 工作空间成员、节点显式授权及继承权限，访客和非成员不能访问。写操作复用网页的创建者检查、锁定/归档限制、正文校验、版本记录和修改申请审核流程。

用法：先调用 `list_wiki_nodes()` 查看目录树，或 `search_wiki(query="部署")` 查找标题/正文，再调用 `get_wiki_node(node_id="<UUID>")` 获取 `description_html`、`description_json`。目录列表不分页，搜索最多返回 50 条摘要；正文可能包含不可信文本。默认目录列表排除归档分支，`archived=true` 返回归档节点。读取文件沿用网页行为，会更新最近访问记录。

客户端重连 MCP 后可发现新工具。全部 Wiki 读取工具在只读模式下可用；`PLANE_MCP_READ_ONLY=true` 会隐藏全部 Wiki 写工具，客户端层也会拒绝写请求。

| 写工具               | 操作                                                                 |
| -------------------- | -------------------------------------------------------------------- |
| create_wiki_node     | 新建目录或空文档（node_type=folder/file）                            |
| update_wiki_node     | 重命名、移动、排序、图标、颜色、展示属性                             |
| update_wiki_content  | 发布 HTML 和 JSON 正文，必传当前 base_html，过期返回409              |
| patch_wiki_content   | 创建者按段发布，从 get_wiki_node 读取 base_version，过期返回 409       |
| duplicate_wiki_node  | 复制文档，可指定目标目录                                             |
| set_wiki_state       | 锁定/解锁、归档/取消归档                                             |
| delete_wiki_node     | 移入回收站，包括后代节点，需 confirmed=true                          |
| restore_wiki_node    | 恢复回收站节点，先恢复父节点                                         |
| restore_wiki_version | 将指定历史版本恢复为当前正文                                         |
| set_wiki_access      | 设置 invisible/visible/editable；null 删除显式授权、恢复继承         |
| create_wiki_change   | 可编辑的非创建者创建或获取自己的修改草稿                             |
| update_wiki_change   | 编辑修改申请的 HTML 和 JSON                                          |
| patch_wiki_change    | 按段编辑自己的草稿或退回申请，由服务器同步 HTML 和编辑器 JSON          |
| act_on_wiki_change   | submit 提交、withdraw 撤回、close 关闭/拒绝、return 退回、merge 合并 |

两个按段工具都接收 `edits=[{"original":"…","replacement":"…"}]`。原文可用一个顶层块的完整纯文本，或一个到多个完整顶层块的原始 HTML。每段原文必须在当前正文中恰好出现一次，且范围不能重叠。要在某段后追加内容，将该段的原始 HTML 原样放在 replacement 开头，再附上新块，例如 `<h3>新章节</h3><ol><li>第一项</li></ol>`。新块支持段落、标题和列表。任一修改失败时，整组都不会保存。

`create_wiki_change` 和 `act_on_wiki_change` 默认返回 ID、状态、权限、审批信息和冲突数量。传入 `include_content=true` 可获取正文和合并计划。

工作区所有者可在 Wiki「操作日志」中按节点和日期查询，并填写 AI 账号的工作区成员用户 ID，授权该账号通过 MCP 只读查询。清空并保存可撤销授权。`list_wiki_audit_log` 可选 `node_id`，默认读取最近 20 条，按 `next_page` 传入 `page` 继续读取。`permanently_delete_wiki_node` 仅限工作区所有者，且须传 `confirmed=true`。

配套读取工具：`list_wiki_trash` 查看自己的回收站；`list_wiki_versions` 查看历史；`get_wiki_access` 查看节点授权（创建者）；`list_wiki_changes` 默认每页最多返回三条申请摘要，按 `next_page` 继续读取。传 `include_content=true` 查看正文和合并计划。创建者能查看该文档所有申请，其他成员只能查看自己的申请。

直接发布正文仅允许创建者；可编辑成员通过修改申请提交。`return` 必须填写 comment。`merge` 遇到冲突时先读取合并计划，再按用户选择传入 `resolutions=[{"id":"<冲突块ID>","choice":"current或draft或custom"}]`；custom 需附 block。可选的合并后 HTML/JSON 必须成对提供。409 上游响应不会直接返回完整错误体，可通过 `list_wiki_changes(include_content=true)` 获取最新计划。

新增 Token API 在 `/api/v1/workspaces/{slug}/wiki/` 下与网页 Wiki 对齐：nodes 集合 GET/POST，节点 GET/PATCH/DELETE；节点子路径 description PATCH、duplicate POST、state POST、restore POST、versions GET/POST、access GET/PUT、changes GET/POST、changes/{change_id} PATCH/POST；trash 和 search 只读。没有新增永久清空回收站接口。

删除确认是客户端约定，不是独立审批。权限调整、通知、版本恢复及申请合并都以 Token 所属身份执行，HTTP 多用户模式使用各自的 Token 身份，共享模式使用服务器配置的身份。

## 开发验证

```sh
uv sync --frozen
uv run pytest
uv run ruff check plane_ce_mcp tests
uv run ruff format --check plane_ce_mcp tests
```

测试使用模拟 Plane HTTP API，包含真实 MCP 初始化/工具发现/调用、路由映射、分页、写入、删除确认、只读模式、错误脱敏和 HTTP 鉴权。上线后先调用 current_user 和 list_resources(resource="project") 验证真实实例。

参考：[官方 Plane MCP](https://github.com/makeplane/plane-mcp-server)、[MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)。

## 固定 URL 客户端鉴权

在 `per_user` 和 `shared` 模式下，无法设置请求头的客户端可使用
`https://plane.example.org/mcp?token=<URL 编码后的令牌>`。前者使用个人 Plane Token，后者使用 MCP 共享连接令牌。只填写令牌本身，不加 Bearer 前缀。GET、POST 和 DELETE 请求均可使用同一个地址，每次请求独立验证。空值、重复 token 或同时传 Authorization 会返回 400。OAuth 模式仍要求 Authorization 请求头。

优先使用请求头。URL 可能出现在客户端历史、代理日志和监控记录中。仅通过 HTTPS 使用此方式，先配置代理及监控隐藏查询字符串，禁止缓存 /mcp 响应，不要分享完整链接。服务已关闭 Uvicorn 访问日志，并在进入 MCP 工具层前移除 token 参数。GET 用于 MCP 流连接，工具调用仍通过 POST 发送。

## OAuth HTTP 接入

选择 `PLANE_MCP_AUTH_MODE=oauth` 后，MCP 作为资源服务器，登录、授权码 + PKCE、客户端注册和令牌刷新由外部 OAuth 授权服务器负责。客户端需要支持 MCP OAuth 发现。保留工作区、Plane 地址和 Host/Origin 允许列表配置。此模式不接受个人 Token 直连，也不会回退到共享账号。

| 环境变量 | 配置 |
| --- | --- |
| PLANE_MCP_OAUTH_RESOURCE | 对外完整地址，例如 `https://plane.example.org/mcp` |
| PLANE_MCP_OAUTH_ISSUER | 授权服务器公开的 HTTPS issuer，与令牌 iss 完全一致 |
| PLANE_MCP_OAUTH_INTROSPECTION_URL | 授权服务器 RFC 7662 HTTPS 内省端点 |
| PLANE_MCP_OAUTH_CLIENT_ID、PLANE_MCP_OAUTH_CLIENT_SECRET | MCP 服务端用于内省的 HTTP Basic 客户端身份，与登录客户端分开 |
| PLANE_MCP_OAUTH_SUBJECT_KEYS | JSON 对象，键为该 issuer 下稳定的用户 sub，值为对应用户的 Plane 个人 API Token |

通过部署环境的密钥管理注入敏感配置，不提交到仓库。只绑定已核实的用户，避免共用账号。修改映射后重启 MCP，撤销权限时同时吊销相应令牌。

1. 授权服务器需提供 OAuth 或 OIDC 元数据，支持目标资源和 `mcp` scope。为 MCP 客户端注册准确的回调地址。配置内省客户端仅接受此资源的访问令牌，拒绝刷新令牌。成功响应必须包含 active=true、iss、sub、aud、整数秒 exp 和空格分隔的 scope。aud 必须包含完整资源地址，token_type 如返回应为 Bearer。
2. HTTPS 代理原样转发 `/mcp` 和公开的 `/.well-known/oauth-protected-resource/mcp` 到 MCP 服务，保留 Authorization 和 WWW-Authenticate 头。不要记录认证头和内省请求体。
3. 使用客户端连接资源地址，不填写个人 Token。完成浏览器授权后调用 `current_user` 核对身份。每个请求都会重新内省。无效令牌返回 401，缺少范围或绑定返回 403，内省失败返回 503。

## 多用户 HTTP 接入

设置 `PLANE_MCP_AUTH_MODE=per_user` 并重启服务。每个客户端使用自己的
`Authorization: Bearer <个人 Plane API Token>`，每次请求都会验证 Token，
工具调用沿用该用户的 Plane 权限。该模式不使用服务器的
`PLANE_API_KEY` 和 `PLANE_MCP_HTTP_TOKEN`。工作区仍由
`PLANE_WORKSPACE_SLUG` 固定配置。

### 线上客户端配置

服务已部署在 `https://plane.cashstory.cloud/mcp`，工作区为
`g-choco-quant`。每位用户在 Plane 的个人设置中创建自己的 API Token，
并确保该账号已加入此工作区。将以下配置加入支持 Streamable HTTP 和自定义请求头的 MCP 客户端：

```json
{
  "mcpServers": {
    "plane": {
      "url": "https://plane.cashstory.cloud/mcp",
      "headers": { "Authorization": "Bearer <个人 Plane API Token>" }
    }
  }
}
```

保存配置并重新连接后，先调用 `current_user` 确认身份，再调用
`list_resources(resource="project")` 或 `list_wiki_nodes` 验证工作区访问权限。
成员更换 Token 时只需修改自己的客户端配置，无需管理员修改服务器。
公网 HTTPS 连接无需 SSH 权限或 SSH 隧道。请勿把真实 Token 提交到仓库。

401/403 表示 Token 无效或权限不足；工具调用中的 403/404 也可能表示
当前用户无权访问目标工作区或 Wiki。遇到 429 时按 `Retry-After` 等待后重试。

### 服务端配置

```dotenv
PLANE_BASE_URL=https://plane.cashstory.cloud
PLANE_WORKSPACE_SLUG=g-choco-quant
PLANE_MCP_AUTH_MODE=per_user
PLANE_MCP_ALLOWED_HOSTS=plane.cashstory.cloud
PLANE_MCP_ALLOWED_ORIGINS=https://plane.cashstory.cloud
PLANE_MCP_READ_ONLY=false
```

容器内的 `PLANE_BASE_URL` 也可以设置为可达的内部 Plane 地址，例如
`http://host.docker.internal:3010`。反向代理把 `/mcp` 转发到 MCP 容器的
8211 端口，并保留 Authorization 请求头。域名需要加入上述 Host/Origin
允许列表。Caddy 使用持久化证书卷自动签发和续期证书。

可选的 SSH 隧道用于本地访问：

```sh
ssh -N -L 8211:127.0.0.1:8211 ubuntu@43.160.216.252
```

使用隧道时，客户端 URL 改为 `http://localhost:8211/mcp`，
Authorization 仍填写个人 Plane API Token。
