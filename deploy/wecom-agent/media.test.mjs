import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { readTaskMessage, saveTaskImages } from "./media.mjs";

const image = { url: "https://example.test/image", aeskey: "key" };
const png = Buffer.from("89504e470d0a1a0a", "hex");

test("extracts the instruction and all images in a mixed message", () => {
  assert.deepEqual(readTaskMessage({
    msgtype: "mixed",
    mixed: { msg_item: [
      { msgtype: "text", text: { content: " 检查截图 " } },
      { msgtype: "image", image },
      { msgtype: "text", text: { content: "看看布局" } },
    ] },
  }), { text: "检查截图\n看看布局", images: [image] });
});

test("opens and removes temporary images around the Codex call", async () => {
  let path;
  await saveTaskImages([image], async (url, key) => {
    assert.deepEqual([url, key], [image.url, image.aeskey]);
    return { buffer: png };
  }, async ([file]) => {
    path = file;
    assert.match(path, /\.png$/);
    assert.deepEqual(await readFile(path), png);
  });
  await assert.rejects(readFile(path), { code: "ENOENT" });
});

test("returns a friendly error and skips Codex when the download fails", async () => {
  await assert.rejects(saveTaskImages([image], async () => {
    throw new Error("Expired");
  }, () => assert.fail("Unexpected Codex call")), /图片下载或解密失败/);
});
