import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { openSessions } from "./sessions.mjs";
import { develop } from "./worker.mjs";

const id = "01a24571-1dd3-76c1-a5d7-8cfa2b2d5376";

test("keeps a mapping after restart and resets only the caller's context", async (t) => {
  const directory = await mkdtemp(join(tmpdir(), "wecom-sessions-"));
  t.after(() => rm(directory, { recursive: true, force: true }));
  const sessions = openSessions(directory);
  sessions.set("group-1/member-1", id);
  sessions.set("group-1/member-2", id);
  const restarted = openSessions(directory);
  assert.equal(restarted.get("group-1/member-1"), id);
  assert.equal(restarted.get("group-2/member-1"), undefined);
  restarted.clear("group-1/member-1");
  assert.equal(restarted.get("group-1/member-1"), undefined);
  assert.equal(restarted.get("group-1/member-2"), id);
});

test("adopts an old conversation once and does not recover it after a reset", async (t) => {
  const directory = await mkdtemp(join(tmpdir(), "wecom-sessions-"));
  t.after(() => rm(directory, { recursive: true, force: true }));
  const sessions = openSessions(directory);
  sessions.set("old-private", id);
  assert.equal(sessions.get("member", ["old-group", "old-private"]), id);
  assert.equal(openSessions(directory).get("member"), id);
  sessions.clear("member");
  assert.equal(openSessions(directory).get("member", ["old-private"]), undefined);
  assert.equal(sessions.get("old-private"), id);
});

test("stores the new Codex session ID and resumes by exact ID with new attachments", async (t) => {
  const cwd = await mkdtemp(join(tmpdir(), "wecom-codex-"));
  t.after(() => rm(cwd, { recursive: true, force: true }));
  const codex = join(cwd, "fake-codex");
  await writeFile(codex, "#!/usr/bin/env node\n" + `
    const args = process.argv.slice(2);
    if (!args.includes("--json") || args.includes("--ephemeral")) process.exit(2);
    if (args.includes("resume") && !args.includes(${JSON.stringify(id)})) process.exit(3);
    process.stdin.resume();
    process.stdin.on("end", () => {
      console.log(JSON.stringify({ type: "thread.started", thread_id: ${JSON.stringify(id)} }));
      console.log(JSON.stringify({ type: "item.completed", item: { type: "agent_message", text: args.slice(args.indexOf("--json") + 1).join(" ") } }));
    });
  `, { mode: 0o700 });
  const git = async (_program, args) => ({
    stdout: args[0] === "symbolic-ref" ? "jt/develop" : "",
  });
  const config = { cwd, codex, branch: "jt/develop", task: "test", signal: new AbortController().signal };
  let actual;
  await develop({ ...config, onSession(id) { actual = id; } }, git);
  assert.equal(actual, id);
  const answer = await develop({ ...config, sessionId: actual, imagePaths: ["/tmp/test.png"] }, git);
  assert.ok(answer.endsWith("resume --image /tmp/test.png " + id + " -"));
});
