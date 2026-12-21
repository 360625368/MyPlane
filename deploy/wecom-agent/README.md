# MyPlane 企业微信开发代理

此服务在 macOS 当前用户会话中由 launchd 守护。需要 Node.js 22+、已登录的 Codex CLI，以及对 MyPlane 的 `origin` 有读取权限的 Git 环境。机器人在企微后台使用 API 长连接模式。

## 首次启动

在仓库根目录切换到 `jt/develop` 后运行下列命令。依次粘贴 Bot ID 和 Secret，每项单独一行并按回车，然后按 Ctrl-D 完成输入。运行配置和独立检出位于 Git 忽略的 `.runtime/wecom-agent/`。

```sh
stty -echo
node deploy/wecom-agent/setup.mjs start "$(command -v codex)"
stty echo
```

能在企微中给机器人发送消息的成员可以直接使用。成员访问范围由企微侧控制。本机重启服务时，运行 `node deploy/wecom-agent/setup.mjs start`。用户退出 macOS 会话或系统重启后，可在重新登录时执行此命令。

## 开发流程

- 成员可私聊或在企微群里 @ 机器人，发送文字、图片或图文混排。一次最多发送 8 张 PNG、JPEG 或 WebP 图片，每张不超过 10 MB。服务一次运行一个任务。
- 代理检出包含 MyPlane 仓库的远端分支和标签，可用来查看代码和比较历史。任务直接在服务配置的 `jt/develop` 分支上开发。每轮先检查分支和工作副本状态。常规开发任务开始前直接使用当前工作副本，发布时再更新代码。
- Codex 在独立工作副本运行。工作区写入沙箱允许网络访问，npm、pnpm 和 Corepack 的缓存存放在该工作副本忽略的 `.runtime/wecom-dependencies/`。成功退出后，服务用描述本轮实际改动的标题提交，并正常推送到 `origin/jt/develop`。即使该轮无需修改文件，也会尝试推送此前未发布的本地提交。若远端领先导致推送被拒绝，服务会拉取并合并远端开发分支，再重试一次。合并有冲突时会中止合并，保留本地提交并报告冲突文件。新任务使用本地提交继续开发。服务禁用由 Codex 发起的命令审批。
- 若工作副本有未提交修改，先到 `.runtime/wecom-agent/MyPlane` 检查并处理，再重发需求。
- 任务开始后显示加载状态，阶段变化时更新同一条企微消息，完成后显示结果。阶段提示来自本地执行事件，无需额外调用 Codex。超出流式回复窗口的任务会在原会话另发结果。超长回复按 UTF-8 字节分条发送，保留完整正文。
- 每项开发任务的最终回复包含 Codex 报告的输入、缓存输入和输出 token。发送 `/状态` 查看当前进度，发送 `/结果` 查看本次服务进程内自己在当前会话提交的最近结果。

## 对话上下文

同一个企微成员在私聊和各群聊中续接同一个 Codex 会话。不同成员各用自己的会话 ID。首次续接优先沿用当前聊天的旧会话，否则尝试沿用该成员的旧私聊会话。服务重启后仍可续接。会话记录保存在本机，Codex 按模型默认阈值自动压缩长上下文。

发送 `/新会话` 可让下一条需求从空白上下文开始。该命令重置你在所有企微聊天中共用的 Codex 会话，旧 Codex 历史文件和 Git 提交会保留。

## 线上部署

任一能使用机器人的成员在私聊里发送 `/部署线上` 即可启动发布，使用服务工作副本 `.runtime/wecom-agent/MyPlane` 上已提交的代码。

1. 拉取远端 `feat-wiki` 和 `jt/develop`。若本地 `feat-wiki` 的未推送提交可从远端快进，则以本地 `feat-wiki` 续跑。两条生产分支分叉时停止发布。需要时将 `jt/develop` 的发布副本 rebase 到选定的生产基线，保留开发分支历史。
2. 切换到 `feat-wiki`，快进合并 rebase 后的发布提交，检查生产脚本语法后推送 `feat-wiki`。
3. 在 `feat-wiki` 执行 `bash ./deploy-production.sh --build`。脚本先构建并迁移，再等待 API 容器的实例接口可用，然后启动 Web 和代理。确认 Web 同源实例接口、API 端口和页面可用后，才报告发布成功。结束后服务切回 `jt/develop`。

服务直接执行固定发布命令，依赖当前 macOS 用户具备 GitHub 推送权限及生产 SSH 权限。失败时可查看 `.runtime/wecom-agent/deployment.log`。部署命令不调用 Codex，token 用量为 0。

```sh
node deploy/wecom-agent/setup.mjs status
node deploy/wecom-agent/setup.mjs stop
tail -f .runtime/wecom-agent/service.log
node --test deploy/wecom-agent/worker.test.mjs
```
