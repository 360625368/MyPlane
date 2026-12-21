import { randomUUID } from "node:crypto";
import { mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const validId = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

export function openSharedSession(directory) {
  mkdirSync(directory, { recursive: true, mode: 0o700 });
  const destination = join(directory, "shared-session");

  function read() {
    try {
      const value = readFileSync(destination, "utf8").trim();
      if (value === "reset") return undefined;
      if (!validId.test(value)) throw new Error("会话记录无效，请发送 /新会话 后重试。");
      return value;
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
      return undefined;
    }
  }

  function write(value) {
    const pending = destination + "." + randomUUID();
    try {
      writeFileSync(pending, value + "\n", { mode: 0o600, flag: "wx" });
      renameSync(pending, destination);
    } finally {
      rmSync(pending, { force: true });
    }
  }

  return {
    get: read,
    set(id) {
      if (!validId.test(id)) throw new Error("Codex 返回了无效的会话 ID。");
      write(id);
    },
    clear() {
      write("reset");
    },
  };
}
