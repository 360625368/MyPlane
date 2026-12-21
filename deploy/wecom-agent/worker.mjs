import { execFile, spawn } from "node:child_process";
import { join } from "node:path";
import { promisify } from "node:util";

const exec = promisify(execFile);

export async function checkWorktree(git, branch) {
  const current = await git("symbolic-ref", "--short", "HEAD").catch(() => null);
  if (current?.stdout.trim() !== branch) throw new Error("工作分支已改变，请在服务工作副本中恢复配置分支。");
  if ((await git("status", "--porcelain")).stdout) {
    throw new Error("服务工作副本有未提交的修改。请先在工作副本中提交或整理修改，然后重发任务。");
  }
  const status = await git("status");
  if (/rebase in progress|currently rebasing|cherry-pick|currently reverting/i.test(status.stdout)) {
    throw new Error("服务工作副本存在未结束的 Git 操作。");
  }
}

function cleanCommitTitle(value) {
  return Array.from(value.replace(/[\p{Cc}\p{Cf}]/gu, " ").replace(/\s+/gu, " ").trim())
    .slice(0, 72).join("").trimEnd();
}

export async function develop({ cwd, branch, codex, task, imagePaths = [], signal, onProgress = () => {}, onUsage = () => {}, sessionId, onSession = () => {} }, run = exec, agent = runAgent) {
  const git = (...args) => run("git", args, { cwd, timeout: 120_000, signal, env: { ...process.env, LC_ALL: "C", GIT_TERMINAL_PROMPT: "0" } });
  await checkWorktree(git, branch);

  const prompt = [
    "你是 MyPlane 专用开发代理。仅处理当前仓库的开发任务，遵守仓库的 AGENTS.md。",
    "始终在配置的开发分支工作。只修改与任务有关的文件。收到线上部署请求时，请用户单独发送 /部署线上。",
    "服务负责提交和推送。若远端领先导致推送被拒绝，服务会拉取并合并远端开发分支，再重试一次。有冲突时保留本地提交并报告。Git 同步和生产部署由服务统一处理。",
    "维护发布流程时，保留 API 就绪检查：迁移后先启动 API，容器内 /api/instances/ 可用后再启动 Web 和代理，并验证 Web 同源实例接口。短时代理 502 不应直接显示维护页。",
    "不要读取或披露凭证。用中文简要说明改动和测试结果。",
    "如果修改了文件，最终消息首行必须是 Commit title: <英文祈使句标题>，用最多 72 个字符概括实际改动，紧接着给出中文摘要。标题只描述具体改动，不能包含凭证、私聊内容或通用占位文字。",
    "",
    task,
  ].join("\n");
  onProgress("正在理解需求并查看项目代码");
  const response = await agent(codex, cwd, prompt, signal, onProgress, onUsage, imagePaths, sessionId, onSession);
  const header = /^Commit title:[ \t]*([^\r\n]*)/i.exec(response.trimStart());
  const answer = header ? response.trimStart().slice(header[0].length).trimStart() : response;
  if ((await git("symbolic-ref", "--short", "HEAD")).stdout.trim() !== branch) {
    throw new Error("工作分支在任务期间发生变化，未自动提交或推送。");
  }
  if ((await git("status", "--porcelain")).stdout) {
    onProgress("正在保存本地提交");
    try {
      await git("add", "--all");
      let title = cleanCommitTitle(header?.[1] ?? "");
      if (!title) {
        const { stdout } = await git("diff", "--cached", "--name-only", "-z");
        const paths = stdout.split("\0").filter(Boolean);
        title = cleanCommitTitle("Update " + (paths[0] ?? "MyPlane") +
          (paths.length > 1 ? " (+" + (paths.length - 1) + ")" : ""));
      }
      await git("commit", "-m", title);
    } catch {
      return "自动提交失败，工作副本保留了本轮修改。\n\n" + answer;
    }
  }

  let commit = (await git("rev-parse", "--short", "HEAD")).stdout.trim();
  const ref = "refs/heads/" + branch;
  onProgress("正在推送 " + branch);
  try {
    const push = () => git("push", "--no-follow-tags", "origin", ref + ":" + ref);
    try {
      await push();
    } catch (error) {
      if (!/\[rejected\].*\((fetch first|non-fast-forward)\)/.test(error.stderr ?? "")) throw error;
      onProgress("远端开发分支已有新提交，正在合并后重试");
      await checkWorktree(git, branch);
      const remoteRef = "refs/remotes/origin/" + branch;
      await git("fetch", "--no-tags", "origin", ref + ":" + remoteRef);
      try {
        await git("merge", "--no-edit", remoteRef);
      } catch (mergeError) {
        const unmerged = await git("diff", "--name-only", "--diff-filter=U");
        if (!unmerged.stdout.trim()) throw mergeError;
        await git("merge", "--abort");
        return "远端合并有冲突，已中止合并。本地提交 " + commit +
          " 已保留。冲突文件：\n" + unmerged.stdout.trim() + "\n\n" + answer;
      }
      commit = (await git("rev-parse", "--short", "HEAD")).stdout.trim();
      await push();
    }
    return "已推送 origin/" + branch + " · " + commit + "\n\n" + answer;
  } catch {
    return "推送 origin/" + branch + " 失败。本地提交 " + commit +
      " 已保留，请检查网络、Git 权限或远端是否有新提交。\n\n" + answer;
  }
}

function runAgent(codex, cwd, prompt, signal, onProgress, onUsage, imagePaths, sessionId, onSession) {
  return new Promise((resolve, reject) => {
    const cache = join(cwd, ".runtime", "wecom-dependencies");
    const images = imagePaths.flatMap((path) => ["--image", path]);
    const turn = sessionId ? ["resume", ...images, sessionId, "-"] : [...images, "-"];
    const child = spawn(codex, [
      "-a", "never", "-c", "sandbox_workspace_write.network_access=true", "--disable", "memories",
      "exec", "--ignore-user-config", "--sandbox", "workspace-write", "--json", ...turn,
    ], {
      cwd,
      env: {
        ...process.env,
        npm_config_cache: join(cache, "npm"),
        PNPM_CONFIG_STORE_DIR: join(cache, "pnpm"),
        COREPACK_HOME: join(cache, "corepack"),
      },
      signal: AbortSignal.any([signal, AbortSignal.timeout(30 * 60_000)]),
      stdio: ["pipe", "pipe", "ignore"],
    });
    let buffer = "";
    let answer = "";
    let startedSession;
    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (chunk) => {
      buffer += chunk;
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        try {
          const event = JSON.parse(line);
          if (event.type === "thread.started") startedSession = event.thread_id;
          if (event.type === "turn.completed" && event.usage) onUsage(event.usage);
          if (event.type === "item.completed" && event.item?.type === "agent_message") {
            answer = event.item.text;
          }
          if (event.type === "item.completed" && event.item?.type === "file_change") {
            onProgress("已修改项目文件，正在继续处理");
          }
          if (event.type === "item.started" && event.item?.type === "command_execution" &&
              /\b(test|pytest|check|check:types|check:lint|typecheck)\b/.test(event.item.command)) {
            onProgress("正在运行项目检查");
          }
        } catch {
          // Codex may emit non-JSON diagnostics.
        }
      }
    });
    child.on("error", () => reject(new Error("Codex 无法启动或任务超时。")));
    child.on("close", (code) => {
      if (code !== 0) {
        reject(new Error(sessionId && !startedSession
          ? "Codex 未能续接会话。若一直失败，可发送 /新会话 后重试。"
          : "Codex 执行失败，请检查本机 Codex 登录和服务工作副本。"));
        return;
      }
      try {
        if (!sessionId && startedSession) onSession(startedSession);
        resolve(answer || "Codex 已结束，未返回任务摘要。");
      } catch (error) {
        reject(error);
      }
    });
    child.stdin.on("error", () => {});
    child.stdin.end(prompt);
  });
}
