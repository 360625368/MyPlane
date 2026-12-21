import { execFile, spawn } from "node:child_process";
import { open } from "node:fs/promises";
import { promisify } from "node:util";
import { checkWorktree } from "./worker.mjs";

const exec = promisify(execFile);
const development = "jt/develop";
const production = "feat-wiki";
const remoteProduction = "refs/remotes/origin/" + production;
const script = "./deploy-production.sh";

function gitFailure(error) {
  const output = error.stderr ?? "";
  if (/non-fast-forward|fetch first|stale info/i.test(output)) return "远端分支已更新，拒绝了这次推送";
  if (/permission denied|authentication failed|write access.*not granted/i.test(output)) return "GitHub 认证失败或当前账号缺少权限";
  if (/could not resolve|temporary failure in name resolution/i.test(output)) return "无法解析 GitHub 主机名";
  if (error.killed || /timed out|connection reset|connection closed/i.test(output)) return "Git 连接超时或中断";
  return Number.isInteger(error.code) ? "Git 退出码 " + error.code : "Git 未返回可识别的错误原因";
}

function scriptFailure(log, error, timedOut) {
  const stages = [
    [/Upload(?:ing|ed) release bundle|Release bundle upload interrupted|naming to .*plane-mcp-mcp:latest[^\n]*done/i, "打包或上传镜像"],
    [/Loaded image:/, "生产端加载镜像"],
    [/Pre-migration backup:/, "数据库迁移"],
    [/Waiting for the API container/, "启动 API"],
    [/Waiting for the instance API on/, "检查代理和 API"],
    [/Checking the HTTPS site/, "检查公网 HTTPS"],
    [/Updating the MCP service/, "更新和检查 MCP 服务"],
  ];
  const stage = stages.findLast(([pattern]) => pattern.test(log))?.[1] ??
    (/building with|exporting to image|load build definition/i.test(log) ? "本地构建或打包镜像" : "连接生产服务器或准备发布");
  const recent = log.split("\n").slice(-90).join("\n");
  const reasons = [
    [/Release bundle upload failed after \d+ attempts/i, "SSH 上传中断，续传重试已用完"],
    [/Remote release bundle is larger/i, "生产端的部分镜像包比本地镜像包更大"],
    [/Assertion failed:.*uv__io_poll/i, "Node.js 的 libuv 轮询断言失败（uv__io_poll）"],
    [/Another production release is running/i, "已有另一项生产发布正在执行"],
    [/Production checkout does not match/i, "生产服务器的 Git 提交与镜像包提交不一致"],
    [/Pre-migration backup failed|not ready for the pre-migration backup/i, "数据库未就绪或迁移前备份失败"],
    [/API did not become ready/i, "API 在等待期限内未就绪"],
    [/HTTPS failed its checks/i, "公网 HTTPS 健康检查失败"],
    [/Public MCP endpoint did not return the expected/i, "MCP 公网端点未返回预期的认证响应"],
    [/closed by remote host|connection (?:reset|timed out)|broken pipe/i, "SSH 连接中断或超时"],
    [/permission denied \(publickey/i, "生产服务器拒绝了 SSH 密钥认证"],
    [/host key verification failed|remote host identification has changed/i, "SSH 主机密钥校验失败"],
    [/no space left on device/i, "磁盘空间不足"],
    [/could not resolve|temporary failure in name resolution|no such host/i, "依赖源或远程主机的 DNS 解析失败"],
    [/failed to solve|executor failed/i, "Docker 构建返回错误"],
  ];
  const recognized = reasons.find(([pattern]) => pattern.test(recent))?.[1];
  const reason = timedOut
    ? "达到 60 分钟超时" + (recognized ? "，最近的错误是" + recognized : "")
    : recognized ?? (Number.isInteger(error.exitCode) ? "脚本退出码 " + error.exitCode + "，日志没有可识别的错误原因" : "脚本未能正常启动或结束");
  return "失败阶段：" + stage + "。原因：" + reason + "。";
}

export async function deployProduction({ cwd, logPath, signal, onProgress }, run = exec, launch = runScript) {
  const env = { ...process.env, LC_ALL: "C", GIT_TERMINAL_PROMPT: "0", DEPLOY_BRANCH: production };
  const git = (...args) => run("git", args, { cwd, env, signal, timeout: 120_000 });
  await checkWorktree(git, development);

  onProgress("正在拉取最新 feat-wiki 和 jt/develop");
  const remoteDevelopment = "refs/remotes/origin/" + development;
  await git("fetch", "--no-tags", "origin",
    "+refs/heads/" + production + ":" + remoteProduction,
    "+refs/heads/" + development + ":" + remoteDevelopment)
    .catch((error) => { throw new Error("拉取发布分支失败：" + gitFailure(error) + "。部署未开始。"); });
  const remoteBase = (await git("rev-parse", remoteProduction)).stdout.trim();
  const localProduction = (await git("rev-parse", "refs/heads/" + production)).stdout.trim();
  const sharedProduction = (await git("merge-base", localProduction, remoteBase)).stdout.trim();
  if (sharedProduction !== localProduction && sharedProduction !== remoteBase) {
    throw new Error("本地和远端 feat-wiki 已分叉，请先合并分支差异。");
  }
  const base = sharedProduction === remoteBase ? localProduction : remoteBase;
  if (base !== remoteBase) onProgress("正在恢复本地尚未推送的 feat-wiki 发布");
  await git("merge", "--ff-only", remoteDevelopment)
    .catch((error) => {
      if (/not possible to fast-forward/i.test(error.stderr ?? "")) {
        throw new Error("本地和远端 jt/develop 已分叉，请先合并分支差异。");
      }
      throw new Error("同步 jt/develop 失败：" + gitFailure(error) + "。部署未开始。");
    });

  let result;
  try {
    let release = (await git("rev-parse", development)).stdout.trim();
    const commonBase = (await git("merge-base", base, release)).stdout.trim();
    if (commonBase !== base) {
      onProgress("正在将 jt/develop 的发布副本 rebase 到最新 feat-wiki");
      await git("switch", "--detach", release);
      try {
        await git("-c", "rebase.autoStash=false", "rebase", base);
      } catch (error) {
        await git("rebase", "--abort").catch(() => {});
        const reason = /conflict|could not apply/i.test((error.stdout ?? "") + (error.stderr ?? ""))
          ? "开发分支与生产分支存在 Git 合并冲突" : gitFailure(error);
        throw new Error("发布副本 rebase 失败：" + reason + "。部署未开始。");
      }
      release = (await git("rev-parse", "HEAD")).stdout.trim();
    }
    onProgress("正在合并到 feat-wiki");
    await git("switch", production);
    await git("merge", "--ff-only", base);
    await git("merge", "--ff-only", release);
    const commit = (await git("rev-parse", "--short", "HEAD")).stdout.trim();
    await run("bash", ["-n", script], { cwd, env, signal, timeout: 10_000 })
      .catch(() => { throw new Error("线上脚本语法检查失败。本地已合并，尚未推送或部署。"); });

    onProgress("正在推送 feat-wiki");
    await git("push", "origin", "HEAD:refs/heads/" + production)
      .catch((error) => { throw new Error("feat-wiki 推送失败：" + gitFailure(error) + "。线上脚本未执行。"); });
    onProgress("正在执行 feat-wiki 线上脚本");
    await launch({ cwd, logPath, env, signal }).catch((error) => {
      throw new Error("feat-wiki 已推送到 " + commit +
        "，但本次部署未确认成功。" + (error.deploymentSummary ?? "线上脚本未能正常执行。") +
        "详细日志位于 .runtime/wecom-agent/deployment.log。");
    });
    result = "线上部署成功。feat-wiki 已发布到 " + commit + "，线上脚本及其健康检查均已通过。";
  } finally {
    try {
      await run("git", ["switch", development], { cwd, env, timeout: 30_000 });
    } catch {
      throw new Error((result ? result + "\n\n" : "") + "服务无法切回 jt/develop，请在本机检查工作副本。");
    }
  }
  return result;
}

async function runScript({ cwd, logPath, env, signal }) {
  const log = await open(logPath, "w+", 0o600);
  const timeout = AbortSignal.timeout(60 * 60_000);
  try {
    await new Promise((resolve, reject) => {
      const child = spawn("bash", [script, "--build"], {
        cwd, env, signal: AbortSignal.any([signal, timeout]),
        stdio: ["ignore", log.fd, log.fd],
      });
      child.once("error", reject);
      child.once("close", (code) => {
        if (code === 0) resolve();
        else reject(Object.assign(new Error("部署脚本退出失败"), { exitCode: code }));
      });
    });
  } catch (error) {
    const size = (await log.stat()).size;
    const tail = Buffer.alloc(Math.min(size, 128 * 1024));
    const { bytesRead } = await log.read(tail, 0, tail.length, size - tail.length);
    throw Object.assign(new Error("部署脚本失败", { cause: error }), {
      deploymentSummary: scriptFailure(tail.toString("utf8", 0, bytesRead), error, timeout.aborted),
    });
  } finally {
    await log.close();
  }
}
