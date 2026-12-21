import { createHash, randomUUID } from "node:crypto";
import { mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const validId = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

export function openSessions(directory) {
  mkdirSync(directory, { recursive: true, mode: 0o700 });
  const pathFor = (key) => join(directory, createHash("sha256").update(key).digest("hex"));

  function read(key) {
    try {
      const value = readFileSync(pathFor(key), "utf8").trim();
      if (value === "reset") return null;
      if (!validId.test(value)) throw new Error("会话记录无效，请发送 /新会话 后重试。");
      return value;
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
      return undefined;
    }
  }

  function write(key, value) {
    const destination = pathFor(key);
    const pending = destination + "." + randomUUID();
    try {
      writeFileSync(pending, value + "\n", { mode: 0o600, flag: "wx" });
      renameSync(pending, destination);
    } finally {
      rmSync(pending, { force: true });
    }
  }

  return {
    get(key, previousKeys = []) {
      const current = read(key);
      if (current !== undefined) return current ?? undefined;
      for (const previousKey of previousKeys) {
        const id = read(previousKey);
        if (id) {
          write(key, id);
          return id;
        }
      }
      return undefined;
    },
    set(key, id) {
      if (!validId.test(id)) throw new Error("Codex 返回了无效的会话 ID。");
      write(key, id);
    },
    clear(key) {
      write(key, "reset");
    },
  };
}
