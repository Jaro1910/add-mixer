// Builds the installation package (PLAN, stage 10). Everything the program needs travels in it, so nothing is
// installed from a terminal: the interface, the core with its own Python and libraries, uv (module environments)
// and FFmpeg (a GPL build, a separate program next to add-mixer, with its licence).
//   node scripts/package.mjs
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const build = path.join(root, "build");
const FFMPEG = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-n8.1-latest-linux64-gpl-8.1.tar.xz";
const UV = "https://github.com/astral-sh/uv/releases/download/0.13.1/uv-x86_64-unknown-linux-gnu.tar.gz";

function run(cmd, args, cwd = root) {
  console.log(`> ${cmd} ${args.join(" ")}`);
  const r = spawnSync(cmd, args, { cwd, stdio: "inherit" });
  if (r.error || r.status !== 0) {
    console.error(`\nFailed: ${cmd}. ${r.error ? r.error.message : ""}`);
    process.exit(1);
  }
}
function fetchInto(url, dir, strip) {
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(build, path.basename(url));
  if (!fs.existsSync(file)) run("curl", ["-fL", "--retry", "3", "-o", file, url]);
  run("tar", ["-xf", file, "-C", dir, `--strip-components=${strip}`]);
}

if (process.platform !== "linux") {
  console.error("This script builds the Ubuntu package.");
  process.exit(1);
}
for (const part of ["python", "site-packages", "bin", "licenses", "unpacked"]) fs.rmSync(path.join(build, part), { recursive: true, force: true });
fs.mkdirSync(build, { recursive: true });

run("npm", ["run", "build"], path.join(root, "app", "ui"));

// Python of the core and the libraries it needs; the core itself is taken from the repo as it is.
run("uv", ["python", "install", "3.12", "--install-dir", path.join(build, "python-all")]);
const python = fs.readdirSync(path.join(build, "python-all")).find((d) => d.startsWith("cpython-3.12") && fs.statSync(path.join(build, "python-all", d)).isDirectory()
  && !fs.lstatSync(path.join(build, "python-all", d)).isSymbolicLink());
fs.cpSync(path.join(build, "python-all", python), path.join(build, "python"), { recursive: true, verbatimSymlinks: true });
run("uv", ["pip", "compile", "--python", path.join(build, "python", "bin", "python3"), "-q", "-o", path.join(build, "requirements.txt"), path.join("core", "pyproject.toml")]);
run("uv", ["pip", "install", "--python", path.join(build, "python", "bin", "python3"), "--target", path.join(build, "site-packages"), "-r", path.join(build, "requirements.txt")]);
fs.rmSync(path.join(build, "site-packages", "bin"), { recursive: true, force: true });

// Programs next to add-mixer, each with its licence.
fetchInto(FFMPEG, path.join(build, "ffmpeg"), 1);
fetchInto(UV, path.join(build, "uv"), 1);
fs.mkdirSync(path.join(build, "bin"));
for (const exe of ["ffmpeg", "ffprobe"]) fs.copyFileSync(path.join(build, "ffmpeg", "bin", exe), path.join(build, "bin", exe));
fs.copyFileSync(path.join(build, "uv", "uv"), path.join(build, "bin", "uv"));
fs.cpSync(path.join(root, "app", "licenses"), path.join(build, "licenses"), { recursive: true });
fs.copyFileSync(path.join(root, "LICENSE"), path.join(build, "licenses", "LICENSE"));
fs.mkdirSync(path.join(build, "licenses", "ffmpeg"));
fs.copyFileSync(path.join(build, "ffmpeg", "LICENSE.txt"), path.join(build, "licenses", "ffmpeg", "LICENSE.txt"));
fs.writeFileSync(path.join(build, "licenses", "ffmpeg", "README.txt"),
  "FFmpeg and ffprobe in the bin folder are separate programs, started by add-mixer as their own processes.\n" +
  "They are a GPL build (it contains libx264), under the licence in LICENSE.txt, not under the licence of add-mixer.\n" +
  `Build: ${FFMPEG}\nBuild scripts: https://github.com/BtbN/FFmpeg-Builds\nSource code: https://ffmpeg.org/download.html\n`);
fs.mkdirSync(path.join(build, "licenses", "uv"));
fs.writeFileSync(path.join(build, "licenses", "uv", "README.txt"),
  "uv in the bin folder is a separate program (Apache-2.0 or MIT): https://github.com/astral-sh/uv\n" +
  "Python in the python folder comes from https://github.com/astral-sh/python-build-standalone; its licences are in python/lib.\n");

run(path.join(root, "node_modules", ".bin", "electron-builder"), ["--linux", ...process.argv.slice(2)]);
console.log("\nThe package is in dist/.");
