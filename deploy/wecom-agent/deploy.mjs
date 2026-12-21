import { execFile, spawn } from "node:child_process";
import { open } from "node:fs/promises";
import { promisify } from "node:util";
import { checkWorktree } from "./worker.mjs";

const exec = promisify(execFile);
const development = "jt/develop";
const production = "feat-wiki";
const remoteProduction = "refs/remotes/origin/" + production;
const script = "./deploy-production.sh";

export async function deployProduction({ cwd, logPath, signal, onProgress }, run = exec, launch = runScript) {
  const env = { ...process.env, LC_ALL: "C", GIT_TERMINAL_PROMPT: "0", DEPLOY_BRANCH: production };
  const git = (...args) => run("git", args, { cwd, env, signal, timeout: 120_000 });
  await checkWorktree(git, development);

  onProgress("正在拉取最新 feat-wiki 和 jt/develop");
  const remoteDevelopment = "refs/remotes/origin/" + development;
  await git("fetch", "--no-tags", "origin",
    "+refs/heads/" + production + ":" + remoteProduction,
    "+refs/heads/" + development + ":" + remoteDevelopment)
    .catch(() => { throw new Error("无法获取最新发布分支或开发分支，部署未开始。"); });
  const remoteBase = (await git("rev-parse", remoteProduction)).stdout.trim();
  const localProduction = (await git("rev-parse", "refs/heads/" + production)).stdout.trim();
  const sharedProduction = (await git("merge-base", localProduction, remoteBase)).stdout.trim();
  if (sharedProduction !== localProduction && sharedProduction !== remoteBase) {
    throw new Error("本地和远端 feat-wiki 已分叉，请先合并分支差异。");
  }
  const base = sharedProduction === remoteBase ? localProduction : remoteBase;
  if (base !== remoteBase) onProgress("正在恢复本地尚未推送的 feat-wiki 发布");
  await git("merge", "--ff-only", remoteDevelopment)
    .catch(() => { throw new Error("本地和远端 jt/develop 已分叉，请先合并分支差异。"); });

  let result;
  try {
    let release = (await git("rev-parse", development)).stdout.trim();
    const commonBase = (await git("merge-base", base, release)).stdout.trim();
    if (commonBase !== base) {
      onProgress("正在将 jt/develop 的发布副本 rebase 到最新 feat-wiki");
      await git("switch", "--detach", release);
      try {
        await git("-c", "rebase.autoStash=false", "rebase", base);
      } catch {
        await git("rebase", "--abort").catch(() => {});
        throw new Error("发布副本 rebase 失败，部署未开始。请在服务工作副本中检查 Git 状态。");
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
      .catch(() => { throw new Error("feat-wiki 推送失败，线上脚本未执行。请检查远端分支是否已更新。"); });
    onProgress("正在执行 feat-wiki 线上脚本");
    await launch({ cwd, logPath, env, signal }).catch(() => {
      throw new Error("feat-wiki 已推送到 " + commit +
        "，但线上脚本未成功结束。请在本机查看 .runtime/wecom-agent/deployment.log。");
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
  const log = await open(logPath, "w", 0o600);
  try {
    await new Promise((resolve, reject) => {
      const child = spawn("bash", [script, "--build"], {
        cwd, env, signal: AbortSignal.any([signal, AbortSignal.timeout(60 * 60_000)]),
        stdio: ["ignore", log.fd, log.fd],
      });
      child.once("error", reject);
      child.once("close", (code) => {
        if (code === 0) resolve();
        else reject(new Error("部署脚本退出码 " + code));
      });
    });
  } finally {
    await log.close();
  }
}
