import assert from "node:assert/strict";
import test from "node:test";
import { createTaskReply } from "./stream.mjs";
import { formatUsage } from "./usage.mjs";

test("updates the same stream only when the stage changes and when the task finishes", async (t) => {
  t.mock.timers.enable({ apis: ["setInterval", "setTimeout", "Date"] });
  const frames = [];
  const client = {
    async replyStream(...args) { frames.push(args); },
    async sendMessage() { assert.fail("Unexpected proactive message"); },
  };
  const frame = { headers: { req_id: "request" } };
  const reply = createTaskReply(client, frame, "owner", "jt/develop");
  reply.update("正在运行项目检查");
  t.mock.timers.tick(30_000);
  reply.update("正在运行项目检查");
  assert.match(reply.status(), /正在运行项目检查/);
  await reply.finish("完成");
  assert.deepEqual(frames.map(([request, id, content, finish]) => [request, id, content, finish]), [
    [frame, frames[0][1], "正在处理…", false],
    [frame, frames[0][1], "正在运行项目检查…", false],
    [frame, frames[0][1], "完成", true],
  ]);
});

test("sends the result proactively if the stream can no longer be finished", async (t) => {
  t.mock.method(console, "error", () => {});
  const messages = [];
  const client = {
    async replyStream(_frame, _id, _content, finish) {
      if (finish) throw new Error("Expired");
    },
    async sendMessage(...args) { messages.push(args); },
  };
  const reply = createTaskReply(client, {}, "owner", "jt/develop");
  await reply.finish("完成");
  assert.deepEqual(messages, [["owner", { msgtype: "markdown", markdown: { content: "完成" } }]]);
});

test("counts cached input as part of input tokens", () => {
  assert.equal(
    formatUsage({ input_tokens: 300, cached_input_tokens: 100, output_tokens: 50 }),
    "Token 用量：共 350（输入 300，其中缓存 100；输出 50）。",
  );
  assert.equal(formatUsage(), "Token 用量：Codex 未返回统计。");
});

test("closes the stream for a long-running task and sends the result separately", async (t) => {
  t.mock.timers.enable({ apis: ["setInterval", "setTimeout", "Date"] });
  const frames = [];
  const messages = [];
  const client = {
    async replyStream(...args) { frames.push(args); },
    async sendMessage(...args) { messages.push(args); },
  };
  const reply = createTaskReply(client, {}, "owner", "jt/develop");
  t.mock.timers.tick(4 * 60_000);
  reply.update("正在运行项目检查");
  await reply.finish("完成");

  assert.deepEqual(frames.filter((frame) => frame[3]).map((frame) => frame[2]), [
    "任务仍在运行，完成后我会在此会话发送结果。也可以用 `/状态` 查看进度。",
  ]);
  assert.equal(frames.length, 2);
  assert.equal(messages[0][1].markdown.content, "完成");
});

test("sends complete UTF-8 results in consecutive byte-bounded messages", async () => {
  const content = "图🙂".repeat(8_000) + "\nToken 用量：123";
  const parts = [];
  const client = {
    async replyStream(_frame, _id, text, finish) { if (finish) parts.push(text); },
    async sendMessage(chat, message) {
      assert.equal(chat, "original-group");
      parts.push(message.markdown.content);
    },
  };
  await createTaskReply(client, {}, "original-group", "jt/develop").finish(content);
  assert.ok(parts.length > 2);
  assert.ok(parts.every((part) => Buffer.byteLength(part) <= 20_480));
  assert.equal(parts.join(""), content);
});
