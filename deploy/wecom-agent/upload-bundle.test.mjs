import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

const helper = fileURLToPath(new URL("./upload-bundle.sh", import.meta.url));

test("resumes from the bytes received before the SSH interruption", async (t) => {
  const directory = await mkdtemp(join(tmpdir(), "myplane-upload-test-"));
  t.after(() => rm(directory, { recursive: true, force: true }));
  const bundle = join(directory, "local bundle");
  const remote = join(directory, "remote bundle");
  const contents = Buffer.from([0, 1, 255, 2, 13, 10, 3]);
  await writeFile(bundle, contents);
  await writeFile(remote, "");
  const output = execFileSync("bash", ["-c", `
    set -euo pipefail
    source "$1"
    bundle=$2
    remote=$3
    ssh_release() {
      case "$1" in
        stat*) wc -c < "$remote" | tr -d '[:space:]' ;;
        *)
          if [[ ! -s "$remote" ]]; then
            head -c 3 >> "$remote"
            return 255
          fi
          cat >> "$remote"
          ;;
      esac
    }
    sleep() { :; }
    upload_release_bundle "$bundle" "$remote"
  `, "bash", helper, bundle, remote], { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });
  assert.match(output, /attempt 2\/5, 3\/7 bytes/);
  assert.deepEqual(await readFile(remote), contents);
});
