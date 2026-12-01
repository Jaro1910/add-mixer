// Runs the core's Python with the given arguments (used by `npm test`).
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const core = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "core");
const py = path.join(core, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
process.exit(spawnSync(py, process.argv.slice(2), { cwd: core, stdio: "inherit" }).status ?? 1);
