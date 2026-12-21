import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "../..");
const runtime = resolve(root, ".runtime/wecom-agent");
const cwd = resolve(runtime, "MyPlane");
const label = "com.myplane.wecom-agent";
const launchDomain = "gui/" + process.getuid();
const plistPath = resolve(runtime, label + ".plist");
const configPath = resolve(runtime, "config.json");
const command = process.argv[2];
const run = (program, args, cwd = root) => execFileSync(program, args, {
  cwd, encoding: "utf8", stdio: ["ignore", "pipe", "inherit"],
}).trim();

if (command === "stop" || command === "status") {
  console.log(run("launchctl", [command === "stop" ? "bootout" : "print", launchDomain + "/" + label]));
} else if (command === "start" || command === "prepare") {
  const codex = process.argv[3];
  if (!existsSync(configPath)) {
    if (!codex?.startsWith("/") || !existsSync(codex)) throw new Error("请提供 Codex CLI 的绝对路径。");
    const [botId, secret] = readFileSync(0, "utf8").trim().split(/\r?\n/).map((line) => line.trim());
    if (!botId || !secret) throw new Error("请从标准输入传入两行，第一行 Bot ID，第二行 Secret。");
    const branch = run("git", ["symbolic-ref", "--short", "HEAD"]);
    const remote = run("git", ["remote", "get-url", "origin"]);
    mkdirSync(runtime, { recursive: true, mode: 0o700 });
    if (!existsSync(cwd)) {
      run("git", ["clone", "--no-local", "--branch", branch, root, cwd]);
      run("git", ["remote", "set-url", "origin", remote], cwd);
      run("git", ["fetch", "--tags", "origin"], cwd);
    } else if (run("git", ["remote", "get-url", "origin"], cwd) !== remote ||
               run("git", ["symbolic-ref", "--short", "HEAD"], cwd) !== branch) {
      throw new Error("现有工作副本与当前分支或远端不符，请检查 " + cwd);
    }
    writeFileSync(configPath, JSON.stringify({ botId, secret, cwd, branch, codex }), {
      mode: 0o600, flag: "wx",
    });
  }

  if (!existsSync(resolve(runtime, "node_modules/@wecom/aibot-node-sdk/package.json"))) {
    run("npm", ["install", "--prefix", runtime, "--cache", resolve(runtime, "npm-cache"),
      "--no-audit", "--no-fund", "--ignore-scripts", "--save-exact", "@wecom/aibot-node-sdk@1.0.7"]);
  }

  const xml = (value) => value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  const string = (value) => "<string>" + xml(value) + "</string>";
  const args = [process.execPath, resolve(here, "service.mjs"), runtime];
  // launchd has a minimal PATH. Keep the caller's executable search path for project tooling.
  writeFileSync(plistPath, `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "https://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key>${string(label)}
<key>ProgramArguments</key><array>${args.map(string).join("")}</array>
<key>EnvironmentVariables</key><dict><key>PATH</key>${string(process.env.PATH)}</dict>
<key>WorkingDirectory</key>${string(runtime)}
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
<key>StandardOutPath</key>${string(resolve(runtime, "service.log"))}
<key>StandardErrorPath</key>${string(resolve(runtime, "service.log"))}
</dict></plist>
`, { mode: 0o600 });
  if (command === "start") {
    run("launchctl", ["bootstrap", launchDomain, plistPath]);
  }
} else {
  throw new Error("用法：node deploy/wecom-agent/setup.mjs start|prepare|status|stop");
}
