import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { taskRoute } from "./access.mjs";
import { deployProduction } from "./deploy.mjs";
import { readTaskMessage, saveTaskImages } from "./media.mjs";
import { openSessions } from "./sessions.mjs";
import { createTaskReply, sendReplyParts, splitReply } from "./stream.mjs";
import { formatUsage } from "./usage.mjs";
import { develop } from "./worker.mjs";

const directory = resolve(process.argv[2]);
const config = JSON.parse(readFileSync(resolve(directory, "config.json"), "utf8"));
const sessions = openSessions(resolve(directory, "sessions"));
const stop = new AbortController();
const seen = new Set();
const require = createRequire(resolve(directory, "package.json"));
const { WSClient } = require("@wecom/aibot-node-sdk");
const client = new WSClient({
  botId: config.botId,
  secret: config.secret,
  maxReconnectAttempts: -1,
  logger: {
    debug() {},
    info() {},
    warn() {},
    error() { console.error("企微 SDK 连接出错，将尝试重新连接。"); },
  },
});
let authenticated = false;
let activeReply;
const lastResults = new Map();

async function reply(id, content, chat) {
  const body = content + "\n\nToken 用量：0（此回复未调用 Codex）。";
  const parts = splitReply(body);
  try {
    await client.replyStream({ headers: { req_id: id } }, randomUUID(), parts[0], true);
    parts.shift();
  } catch {
    console.error("企微流式回复发送失败");
  }
  await sendReplyParts(client, chat, parts)
    .catch(() => console.error("企微备用或后续回复发送失败"));
}

async function receive({ headers, body }) {
  const id = headers?.req_id;
  const user = body?.from?.userid;
  const groupChat = body?.chattype === "group" ? body.chatid : undefined;
  const messageId = body?.msgid || id;
  if (!id || !user || !messageId) {
    if (body?.chattype === "group") console.warn("企微群聊回调缺少请求或发送者标识");
    return;
  }
  if (seen.has(messageId)) return;
  const privateChat = body.chattype === "single";
  if (!privateChat && !groupChat) {
    if (body.chattype === "group") console.warn("企微群聊回调缺少群聊标识");
    return;
  }
  const respond = (content) => reply(id, content, groupChat ?? user);
  if (groupChat) console.info("收到企微群聊回调");
  const { text, images } = readTaskMessage(body);
  const command = images.length ? "" : text;
  const route = taskRoute(body);
  if (!route) return;
  seen.add(messageId);
  if (seen.size > 1024) seen.delete(seen.values().next().value);

  if (!text && !images.length) {
    if (groupChat) await respond("我在。请 @我 并在同一条消息写上需求，也可以发送 /状态。");
    return;
  }
  if (/^\/(?:绑定|邀请|成员|撤销|加入)(?:\s|$)/u.test(command)) {
    await respond("现在可以直接使用机器人。请发送开发需求或 /状态。");
    return;
  }
  if (command === "/部署线上" && !route.privateChat) {
    await respond("请在私聊中发送 /部署线上。");
    return;
  }
  if (command === "/状态") {
    await respond(activeReply?.reply.status() ?? "我现在空闲，直接发下一项 MyPlane 需求即可。");
    return;
  }
  if (command === "/结果") {
    const result = activeReply?.key === route.key ? activeReply.reply.status() : lastResults.get(route.key);
    await respond(result ?? "本会话中没有你的任务结果。");
    return;
  }
  if (command === "/新会话") {
    if (activeReply?.memberKey === route.memberKey) {
      await respond("你还有任务运行中，请等任务结束再开启新会话。");
      return;
    }
    sessions.clear(route.memberKey);
    lastResults.delete(route.key);
    await respond("已开启新会话。下一条开发需求将从新的上下文开始。");
    return;
  }
  if (activeReply) {
    await respond("我正在处理另一项任务。当前任务结束后，请再发这条需求。");
    return;
  }

  const taskReply = createTaskReply(client, { headers }, route.chat, config.branch);
  activeReply = { key: route.key, memberKey: route.memberKey, reply: taskReply };
  let lastResult;
  let usage;
  let modelStarted = false;
  let sessionSaveFailed = false;
  try {
    if (images.length) taskReply.update("正在接收图片");
    const task = text || "查看附件，简要描述与 MyPlane 有关的内容，并询问用户希望如何处理。不要修改文件。";
    const result = command === "/部署线上"
      ? await deployProduction({
        cwd: config.cwd,
        logPath: resolve(directory, "deployment.log"),
        signal: stop.signal,
        onProgress: taskReply.update,
      })
      : await saveTaskImages(images, client.downloadFile.bind(client), (imagePaths) => develop({
          ...config,
          task: route.privateChat ? task : "本轮来自企微群聊，回复对群成员可见。\n\n" + task,
          imagePaths,
          sessionId: sessions.get(route.memberKey, [route.key, route.privateKey]),
          onSession(id) {
            try {
              sessions.set(route.memberKey, id);
            } catch {
              sessionSaveFailed = true;
              console.error("无法记录企微 Codex 会话");
            }
          },
          signal: stop.signal,
          onProgress(progress) {
            modelStarted = true;
            taskReply.update(progress);
          },
          onUsage(report) {
            usage = report;
          },
        }));
    lastResult = result;
  } catch (error) {
    lastResult = "这次任务没有完成。\n\n" + error.message;
    console.error("开发任务结束，发生错误");
  } finally {
    if (sessionSaveFailed) lastResult += "\n\n本轮会话未能保存，下一条需求可能无法续接。";
    lastResult += "\n\n" + (modelStarted ? formatUsage(usage) : "Token 用量：0（未调用 Codex）。");
    lastResults.delete(route.key);
    lastResults.set(route.key, lastResult);
    if (lastResults.size > 128) lastResults.delete(lastResults.keys().next().value);
    await taskReply.finish(lastResult)
      .catch(() => console.error("企微结果发送失败，可在原会话发送 /结果 查询"));
    activeReply = undefined;
  }
}

client.on("authenticated", () => {
  authenticated = true;
  console.log("企业微信机器人已认证");
});
client.on("disconnected", () => { authenticated = false; });
client.on("error", () => console.error("企微连接错误"));
client.on("message", (frame) => {
  if (authenticated) receive(frame).catch(() => console.error("无法处理企微消息"));
});

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.once(signal, () => {
    stop.abort();
    client.disconnect();
  });
}

client.connect();
