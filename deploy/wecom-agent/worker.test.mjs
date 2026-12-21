import assert from "node:assert/strict";
import test from "node:test";
import { develop } from "./worker.mjs";

const input = {
  cwd: "/test",
  branch: "jt/develop",
  codex: "/codex",
  task: "实现功能",
  signal: new AbortController().signal,
};

function fixture({ branch = "jt/develop", status = "", changes = "", rejectPush = false, response = "Commit title: Document Wiki navigation\n\n完成" } = {}) {
  const calls = [];
  let started = false;
  const run = async (program, args) => {
    assert.equal(program, "git");
    const command = args.join(" ");
    calls.push(command);
    if (command === "symbolic-ref --short HEAD") return { stdout: branch + "\n" };
    if (command === "status --porcelain") return { stdout: started ? changes : status };
    if (command === "rev-parse --short HEAD") return { stdout: "abc1234\n" };
    if (command === "diff --cached --name-only -z") return { stdout: "README.md\0docs/wiki.md\0" };
    if (args[0] === "push" && rejectPush) throw new Error("non-fast-forward");
    return { stdout: "" };
  };
  const agent = async (_codex, _cwd, prompt) => {
    assert.match(prompt, /实现功能/);
    calls.push("agent");
    started = true;
    return response;
  };
  return { calls, run, agent };
}

test("starts without a fetch or rebase and pushes after a successful task", async () => {
  const { calls, run, agent } = fixture();
  assert.match(await develop(input, run, agent), /已推送 origin\/jt\/develop · abc1234/);
  assert.deepEqual(calls, [
    "symbolic-ref --short HEAD", "status --porcelain", "status", "agent",
    "symbolic-ref --short HEAD", "status --porcelain", "rev-parse --short HEAD",
    "push --no-follow-tags origin refs/heads/jt/develop:refs/heads/jt/develop",
  ]);
});

test("does not start on another branch", async () => {
  const { calls, run, agent } = fixture({ branch: "feat-wiki" });
  await assert.rejects(develop(input, run, agent), /工作分支已改变/);
  assert.deepEqual(calls, ["symbolic-ref --short HEAD"]);
});

test("does not start when the previous task left uncommitted changes", async () => {
  const { calls, run, agent } = fixture({ status: " M README.md" });
  await assert.rejects(develop(input, run, agent), /未提交的修改/);
  assert.deepEqual(calls, ["symbolic-ref --short HEAD", "status --porcelain"]);
});

test("commits task changes before pushing the development branch", async () => {
  const { calls, run, agent } = fixture({ changes: " M README.md" });
  const result = await develop(input, run, agent);
  assert.match(result, /已推送/);
  assert.doesNotMatch(result, /Commit title:/);
  assert.deepEqual(calls.slice(-4), [
    "add --all", "commit -m Document Wiki navigation", "rev-parse --short HEAD",
    "push --no-follow-tags origin refs/heads/jt/develop:refs/heads/jt/develop",
  ]);
});

test("reports a failed ordinary push and preserves the local commit", async () => {
  const { calls, run, agent } = fixture({ changes: " M README.md", rejectPush: true });
  assert.match(await develop(input, run, agent), /推送 origin\/jt\/develop 失败。本地提交 abc1234 已保留/);
  assert.equal(calls.filter((call) => call.startsWith("push ")).length, 1);
  assert.ok(calls.every((call) => !call.includes("--force")));
});

test("merges remote changes and retries a non-fast-forward push once", async () => {
  const { calls, run, agent } = fixture();
  let pushes = 0;
  const runGit = async (program, args) => {
    const result = await run(program, args);
    if (args[0] === "push" && ++pushes === 1) {
      throw Object.assign(new Error("push rejected"), { stderr: "! [rejected] HEAD -> jt/develop (fetch first)" });
    }
    return args[0] === "rev-parse" && pushes ? { stdout: "def5678\n" } : result;
  };
  assert.match(await develop(input, runGit, agent), /已推送 origin\/jt\/develop · def5678/);
  assert.deepEqual(calls.slice(-4), [
    "fetch --no-tags origin refs/heads/jt/develop:refs/remotes/origin/jt/develop",
    "merge --no-edit refs/remotes/origin/jt/develop",
    "rev-parse --short HEAD",
    "push --no-follow-tags origin refs/heads/jt/develop:refs/heads/jt/develop",
  ]);
  assert.equal(pushes, 2);
});

test("aborts a conflicting merge and reports the files without retrying the push", async () => {
  const { calls, run, agent } = fixture();
  const runGit = async (program, args) => {
    const result = await run(program, args);
    if (args[0] === "push") {
      throw Object.assign(new Error("push rejected"), { stderr: "! [rejected] HEAD -> jt/develop (non-fast-forward)" });
    }
    if (args[0] === "merge" && args[1] === "--no-edit") throw new Error("merge conflict");
    if (args[0] === "diff") return { stdout: "README.md\n" };
    return result;
  };
  assert.match(await develop(input, runGit, agent), /已中止合并。本地提交 abc1234 已保留。冲突文件：\nREADME.md/);
  assert.equal(calls.at(-1), "merge --abort");
  assert.equal(calls.filter((call) => call.startsWith("push ")).length, 1);
});

test("uses staged paths as a fallback when Codex supplies no title", async () => {
  const { calls, run, agent } = fixture({ changes: " M README.md", response: "完成" });
  await develop(input, run, agent);
  assert.ok(calls.includes("commit -m Update README.md (+1)"));
});
