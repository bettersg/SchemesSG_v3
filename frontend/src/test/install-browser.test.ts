import { spawnSync } from "node:child_process";
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

const script = resolve(process.cwd(), "../scripts/install-browser.sh");
const TRY = "timeout --kill-after=5s 90s npm exec -- playwright install --with-deps webkit";
let bin: string;

/** Runs the script with stand-ins for the system commands. `results` is how each try ends. */
function install(results: number[]) {
  const log = join(bin, "log");
  const fake = (name: string, body: string) => {
    writeFileSync(join(bin, name), `#!/bin/bash\necho "${name} $*" >> "${log}"\n${body}\n`);
    chmodSync(join(bin, name), 0o755);
  };
  fake("timeout", `results=(${results.join(" ")})\nexit "\${results[$(grep -c '^timeout' "${log}") - 1]}"`);
  fake("sudo", "");
  const run = spawnSync(script, ["webkit"], {
    encoding: "utf8",
    env: { ...process.env, PATH: `${bin}:${process.env.PATH}` },
  });
  return { status: run.status, output: run.stdout, commands: readFileSync(log, "utf8").trim().split("\n") };
}

beforeEach(() => {
  bin = mkdtempSync(join(tmpdir(), "install-browser-"));
});
afterEach(() => rmSync(bin, { recursive: true }));

describe("installing a browser in CI", () => {
  it("installs once when the first try works", () => {
    const { status, output, commands } = install([0]);
    expect(status).toBe(0);
    expect(output).toBe("");
    expect(commands).toEqual([TRY]);
  });

  it("stops a slow try, leaves out the slow mirror and tries again", () => {
    const { status, output, commands } = install([124, 0]);
    expect(status).toBe(0);
    expect(output).toContain("::warning");
    expect(output).toContain("Try 1 of 3 to install webkit was still running after 90s");
    expect(commands).toEqual([
      TRY,
      "sudo pkill -x apt-get",
      "sudo pidwait -x apt-get",
      "sudo pidwait -x dpkg",
      "sudo dpkg --configure -a",
      "sudo sed -i /priority:1$/d /etc/apt/apt-mirrors.txt",
      TRY,
    ]);
  });

  it("ends with an error when every try fails", () => {
    const { status, output, commands } = install([124, 1, 137]);
    expect(status).toBe(1);
    expect(output).toContain("Try 2 of 3 to install webkit failed with exit code 1");
    expect(output).toContain("::error title=Browser install failed::webkit could not be installed in 3 tries");
    expect(commands.filter((command) => command.startsWith("timeout"))).toHaveLength(3);
  });

  it.each(["nightly-browser.yml", "pr-quality.yml"])("is how %s installs every browser", (file) => {
    const workflow = readFileSync(resolve(process.cwd(), "../.github/workflows", file), "utf8");
    expect(workflow).toContain("run: ../scripts/install-browser.sh");
    expect(workflow).not.toContain("playwright install");
  });
});
