import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { deployProduction } from "./deploy.mjs";

function git(cwd, ...args) {
  return execFileSync("git", args, { cwd, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).trim();
}

async function fixture(t, conflict = false) {
  const directory = await mkdtemp(join(tmpdir(), "myplane-deploy-test-"));
  t.after(() => rm(directory, { recursive: true, force: true }));
  const origin = join(directory, "origin.git");
  const upstream = join(directory, "upstream");
  const cwd = join(directory, "worker");
  git(directory, "init", "--bare", "--initial-branch=feat-wiki", origin);
  git(directory, "clone", origin, upstream);
  for (const [key, value] of [["user.name", "Deploy Test"], ["user.email", "test@example.test"]]) {
    git(upstream, "config", key, value);
  }
  await writeFile(join(upstream, "deploy-production.sh"), "#!/bin/bash\nexit 0\n");
  await writeFile(join(upstream, "code.txt"), "base\n");
  git(upstream, "add", ".");
  git(upstream, "commit", "-m", "Base");
  git(upstream, "push", "origin", "feat-wiki");
  git(directory, "clone", "--single-branch", "--branch", "feat-wiki", origin, cwd);
  git(cwd, "config", "user.name", "Deploy Test");
  git(cwd, "config", "user.email", "test@example.test");
  git(cwd, "switch", "-c", "jt/develop");
  await writeFile(join(cwd, "code.txt"), "development\n");
  git(cwd, "commit", "-am", "Local development");
  git(cwd, "push", "origin", "jt/develop");
  await writeFile(join(upstream, conflict ? "code.txt" : "upstream.txt"), "upstream\n");
  git(upstream, "add", ".");
  git(upstream, "commit", "-m", "Latest feat-wiki");
  git(upstream, "push", "origin", "feat-wiki");
  const latest = git(upstream, "rev-parse", "HEAD");
  return { cwd, origin, latest, signal: new AbortController().signal, onProgress() {} };
}

test("rebases development, publishes feat-wiki, deploys from feat-wiki, and restores development", async (t) => {
  const input = await fixture(t);
  const { cwd, origin, latest } = input;
  const dev = git(cwd, "rev-parse", "jt/develop");
  let launched = false;
  const summary = await deployProduction(input, undefined, async ({ env }) => {
    launched = true;
    assert.equal(env.DEPLOY_BRANCH, "feat-wiki");
    assert.equal(git(cwd, "branch", "--show-current"), "feat-wiki");
    assert.equal(git(cwd, "rev-parse", "HEAD^"), latest);
    assert.equal(git(origin, "rev-parse", "feat-wiki"), git(cwd, "rev-parse", "HEAD"));
    assert.notEqual(git(cwd, "rev-parse", "HEAD"), dev);
  });
  assert.ok(launched);
  assert.match(summary, /线上部署成功/);
  assert.equal(git(origin, "rev-parse", "jt/develop"), dev);
  assert.equal(git(cwd, "rev-parse", "jt/develop"), dev);
  assert.equal(git(cwd, "branch", "--show-current"), "jt/develop");
});

test("aborts a conflicting rebase before publishing or running the deployment script", async (t) => {
  const input = await fixture(t, true);
  const { cwd, origin, latest } = input;
  const original = git(cwd, "rev-parse", "HEAD");
  await assert.rejects(deployProduction(input, undefined, () => assert.fail("Unexpected deployment")), /rebase 失败/);
  assert.equal(git(cwd, "branch", "--show-current"), "jt/develop");
  assert.equal(git(cwd, "rev-parse", "HEAD"), original);
  assert.equal(git(origin, "rev-parse", "feat-wiki"), latest);
  assert.equal(git(cwd, "status", "--porcelain"), "");
});

test("publishes a resolved merge intact when development already contains feat-wiki", async (t) => {
  const input = await fixture(t, true);
  const { cwd, origin, latest } = input;
  git(cwd, "fetch", "origin", "feat-wiki");
  assert.throws(() => git(cwd, "merge", "--no-commit", latest));
  await writeFile(join(cwd, "code.txt"), "development and upstream\n");
  git(cwd, "add", "code.txt");
  git(cwd, "commit", "-m", "Resolve conflicting edits");
  const resolved = git(cwd, "rev-parse", "HEAD");
  let launched = false;
  await deployProduction(input, undefined, async () => {
    launched = true;
    assert.equal(git(cwd, "rev-parse", "HEAD"), resolved);
    assert.equal(git(origin, "rev-parse", "feat-wiki"), resolved);
  });
  assert.ok(launched);
  assert.equal(git(cwd, "branch", "--show-current"), "jt/develop");
  assert.equal(git(cwd, "rev-parse", "HEAD"), resolved);
});

test("resumes an unpushed production commit and releases newer remote development", async (t) => {
  const input = await fixture(t);
  const { cwd, origin, latest } = input;
  git(cwd, "fetch", "origin", "feat-wiki");
  git(cwd, "switch", "feat-wiki");
  git(cwd, "merge", "--ff-only", latest);
  await writeFile(join(cwd, "pending.txt"), "pending release\n");
  git(cwd, "add", "pending.txt");
  git(cwd, "commit", "-m", "Pending release");
  const pending = git(cwd, "rev-parse", "HEAD");
  git(cwd, "update-ref", "refs/remotes/origin/feat-wiki", pending);
  git(cwd, "switch", "jt/develop");
  await writeFile(join(cwd, "new.txt"), "latest development\n");
  git(cwd, "add", "new.txt");
  git(cwd, "commit", "-m", "New development");
  const latestDevelopment = git(cwd, "rev-parse", "HEAD");
  git(cwd, "push", "origin", "jt/develop");
  git(cwd, "reset", "--hard", "HEAD^");

  const summary = await deployProduction(input, undefined, async () => {
    const release = git(cwd, "rev-parse", "HEAD");
    assert.equal(git(origin, "rev-parse", "feat-wiki"), release);
    git(cwd, "merge-base", "--is-ancestor", pending, release);
    assert.equal(git(cwd, "show", "HEAD:new.txt"), "latest development");
  });
  assert.match(summary, /线上部署成功/);
  assert.equal(git(cwd, "rev-parse", "HEAD"), latestDevelopment);
});

test("refuses to publish when the production branch has diverged", async (t) => {
  const input = await fixture(t);
  const { cwd, origin, latest } = input;
  git(cwd, "switch", "feat-wiki");
  await writeFile(join(cwd, "pending.txt"), "diverged release\n");
  git(cwd, "add", "pending.txt");
  git(cwd, "commit", "-m", "Diverged release");
  const pending = git(cwd, "rev-parse", "HEAD");
  git(cwd, "switch", "jt/develop");
  await assert.rejects(deployProduction(input, undefined, () => assert.fail("Unexpected deployment")), /已分叉/);
  assert.equal(git(cwd, "rev-parse", "feat-wiki"), pending);
  assert.equal(git(origin, "rev-parse", "feat-wiki"), latest);
});

test("reports the upload failure without exposing the raw SSH log", async (t) => {
  const input = await fixture(t);
  const { cwd } = input;
  const logPath = join(cwd, "..", "deployment.log");
  await writeFile(join(cwd, "deploy-production.sh"), [
    "#!/bin/bash",
    "echo 'Uploading release bundle (attempt 5/5, 120/240 bytes already received).'",
    "echo 'Connection to private.example closed by remote host.' >&2",
    "echo 'Release bundle upload failed after 5 attempts.' >&2",
    "exit 1",
    "",
  ].join("\n"));
  git(cwd, "commit", "-am", "Simulate interrupted upload");

  await assert.rejects(deployProduction({ ...input, logPath }), (error) => {
    assert.match(error.message, /失败阶段：打包或上传镜像。原因：SSH 上传中断，续传重试已用完/);
    assert.doesNotMatch(error.message, /private\.example/);
    return true;
  });
  assert.equal(git(cwd, "branch", "--show-current"), "jt/develop");
});
