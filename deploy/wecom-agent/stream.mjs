import { randomUUID } from "node:crypto";

const streamWindow = 4 * 60_000;

const markdownLimit = 20_480;

export function splitReply(content) {
  if (Buffer.byteLength(content) <= markdownLimit) return [content];
  const bytes = Buffer.from(content);
  const parts = [];
  for (let start = 0; start < bytes.length;) {
    let end = Math.min(start + markdownLimit, bytes.length);
    if (end < bytes.length) {
      while ((bytes[end] & 0xc0) === 0x80) end--;
      const newline = bytes.lastIndexOf(10, end - 1);
      if (newline >= start + markdownLimit / 2) end = newline + 1;
    }
    parts.push(bytes.toString("utf8", start, end));
    start = end;
  }
  return parts;
}

export async function sendReplyParts(client, chat, parts) {
  for (const content of parts) {
    await client.sendMessage(chat, { msgtype: "markdown", markdown: { content } });
  }
}

export function createTaskReply(client, frame, chat, branch) {
  const streamId = randomUUID();
  const startedAt = Date.now();
  let stage = "收到，我先检查工作副本";
  let streamClosed = false;
  let windowEnded = false;
  let sending = Promise.resolve();

  function send(content, finish) {
    sending = sending.then(async () => {
      if (streamClosed) return;
      try {
        await client.replyStream(frame, streamId, content, finish);
      } catch {
        streamClosed = true;
        console.error("企微流式回复失败");
      }
    });
    return sending;
  }

  function status() {
    const seconds = Math.floor((Date.now() - startedAt) / 1000);
    const elapsed = seconds >= 60 ? Math.floor(seconds / 60) + " 分钟" : seconds + " 秒";
    return stage + "。\n\n分支 `" + branch + "` · 已用时 " + elapsed;
  }

  void send("正在处理…", false);
  const windowTimer = setTimeout(() => {
    windowEnded = true;
    void send("任务仍在运行，完成后我会在此会话发送结果。也可以用 `/状态` 查看进度。", true)
      .then(() => { streamClosed = true; });
  }, streamWindow);

  return {
    update(progress) {
      if (stage === progress) return;
      stage = progress;
      if (!windowEnded && !streamClosed) void send(progress + "…", false);
    },
    status,
    async finish(content) {
      clearTimeout(windowTimer);
      await sending;
      const parts = splitReply(content);
      if (!streamClosed) {
        await send(parts[0], true);
        if (!streamClosed) parts.shift();
      }
      await sendReplyParts(client, chat, parts);
    },
  };
}
