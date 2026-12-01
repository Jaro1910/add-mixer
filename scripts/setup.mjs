// One-time setup, same on Ubuntu and Windows: core environment (uv), interface packages, interface build.
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const win = process.platform === "win32";

function run(cmd, args, cwd = root) {
  console.log(`> ${cmd} ${args.join(" ")}`);
  const r = spawnSync(cmd, args, { cwd, stdio: "inherit", shell: win });
  if (r.error || r.status !== 0) {
    console.error(`\nFailed: ${cmd}. ${r.error ? r.error.message : ""}`);
    if (cmd === "uv") console.error("Install uv first: https://docs.astral.sh/uv/getting-started/installation/");
    process.exit(1);
  }
}

const core = path.join(root, "core");
if (!existsSync(path.join(core, ".venv"))) run("uv", ["venv", "--python", "3.12", ".venv"], core);
run("uv", ["pip", "install", "--python", path.join(".venv", win ? "Scripts/python.exe" : "bin/python"), "-e", ".[dev]"], core);
run("npm", ["install"], path.join(root, "app", "ui"));
run("npm", ["run", "build"], path.join(root, "app", "ui"));
console.log("\nReady. Start the program with: npm start");
