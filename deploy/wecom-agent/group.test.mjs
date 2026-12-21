import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

test("handles WeCom group callbacks and replies in the original group", async (t) => {
  const directory = await mkdtemp(join(tmpdir(), "myplane-group-"));
  t.after(() => rm(directory, { force: true, recursive: true }));
  const sdk = join(directory, "node_modules", "@wecom", "aibot-node-sdk");
  await mkdir(sdk, { recursive: true });
  await writeFile(join(directory, "config.json"), JSON.stringify({ cwd: directory, branch: "jt/develop" }));
  await writeFile(join(sdk, "index.js"), `
    const { EventEmitter } = require("node:events");
    exports.WSClient = class extends EventEmitter {
      connect() {
        this.emit("authenticated");
        for (const [id, userid, content] of [
          ["empty", "owner", ""],
          ["status", "member", "@Plane /状态"],
          ["production", "owner", "@Plane\\u2005/部署线上"],
          ["newMember", "guest", "/状态"],
          ["reset", "member", "@Plane /新会话"],
          ["fallback", "member", "@Plane"],
          ["firstTask", "owner", "@Plane 检查项目"],
          ["secondTask", "guest", "@Plane 修改项目"],
          ["busyReset", "guest", "@Plane /新会话"],
        ]) {
          this.emit("message", {
            headers: { req_id: id },
            body: { msgid: id, msgtype: "text", chattype: "group", chatid: "group1", from: { userid }, text: { content } },
          });
        }
      }
      async replyStream(frame, _stream, content) {
        if (frame.headers.req_id === "fallback") throw new Error("Unavailable stream");
        console.log("REPLY " + JSON.stringify([frame.headers.req_id, content]));
      }
      async sendMessage(chat, { markdown }) {
        console.log("REPLY " + JSON.stringify([chat, markdown.content]));
      }
    };
  `);
  const service = fileURLToPath(new URL("./service.mjs", import.meta.url));
  const { stdout } = await promisify(execFile)(process.execPath, [service, directory], { timeout: 5000 });
  const replies = Object.fromEntries(stdout.split("\n")
    .filter((line) => line.startsWith("REPLY ")).map((line) => JSON.parse(line.slice(6))));
  assert.match(replies.empty, /我在/);
  assert.match(replies.status, /空闲/);
  assert.match(replies.production, /在私聊中/);
  assert.match(replies.newMember, /空闲/);
  assert.match(replies.reset, /已重置共享会话.*对所有成员生效/);
  assert.match(replies.group1, /我在/);
  assert.match(replies.secondTask, /未排队.*重新发送/);
  assert.match(replies.busyReset, /正在处理任务.*再重置共享会话/);
});
