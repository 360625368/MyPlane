import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

function items(message) {
  if (message?.msgtype === "mixed") return message.mixed?.msg_item ?? [];
  if (message?.msgtype === "text" || message?.msgtype === "image") return [message];
  return [];
}

export function readTaskMessage(message) {
  const parts = items(message);
  let text = parts.filter((part) => part.msgtype === "text")
    .map((part) => part.text?.content?.trim()).filter(Boolean).join("\n");
  if (message.chattype === "group") {
    text = text.replace(/^(?:@[^\r\n\u2005\u00a0]+[\u2005\u00a0]\s*)+/u, "").trim();
    text = text.replace(/^@[^\n]+?\s+(?=\/(?:状态|结果|新会话|部署线上|邀请|成员|撤销|加入)(?:\s|$))/u, "");
    if (/^@[^\s@]+$/u.test(text)) text = "";
  }
  const images = [...parts, ...items(message.quote)].filter((part) => part.msgtype === "image")
    .map((part) => part.image);
  return { text, images };
}

function imageExtension(buffer) {
  if (buffer.subarray(0, 8).equals(Buffer.from("89504e470d0a1a0a", "hex"))) return "png";
  if (buffer.subarray(0, 3).equals(Buffer.from("ffd8ff", "hex"))) return "jpg";
  if (buffer.toString("ascii", 0, 4) === "RIFF" && buffer.toString("ascii", 8, 12) === "WEBP") return "webp";
  return undefined;
}

export async function saveTaskImages(images, download, run) {
  if (!images.length) return run([]);
  if (images.length > 8) throw new Error("每次最多发送 8 张图片，请分批发送。");

  const directory = await mkdtemp(join(tmpdir(), "myplane-wecom-"));
  try {
    const paths = [];
    for (const image of images) {
      if (!image?.url?.startsWith("https://") || !image.aeskey) {
        throw new Error("企微没有提供可用的图片下载信息，请重新发送原图。");
      }
      const { buffer } = await download(image.url, image.aeskey).catch(() => {
        throw new Error("图片下载或解密失败，请在企微里重新发送。");
      });
      const extension = imageExtension(buffer);
      if (!extension) throw new Error("请发送 PNG、JPEG 或 WebP 图片。");
      if (buffer.length > 10 * 1024 * 1024) throw new Error("单张图片请控制在 10 MB 以内。");
      const path = join(directory, (paths.length + 1) + "." + extension);
      await writeFile(path, buffer, { mode: 0o600 });
      paths.push(path);
    }
    return await run(paths);
  } finally {
    await rm(directory, { recursive: true, force: true }).catch(() => console.error("无法清理企微图片临时目录"));
  }
}
