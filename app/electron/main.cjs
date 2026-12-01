// Electron main process: starts the Python core, then opens the interface it serves.
const { app, BrowserWindow, dialog, ipcMain, shell } = require("electron");
const { spawn } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

// From the repo the core runs in the environment made by "npm run setup". In the installed package everything
// travels with the program: the core's Python and libraries, uv and FFmpeg (resources folder).
const packed = app.isPackaged ? process.resourcesPath : null;
const root = packed ? path.join(packed, "addmixer") : path.resolve(__dirname, "..", "..");
const coreDir = path.join(root, "core");
const python = packed
  ? path.join(packed, "python", process.platform === "win32" ? "python.exe" : "bin/python3")
  : path.join(coreDir, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const coreEnv = packed
  ? { PYTHONPATH: path.join(packed, "site-packages"), PYTHONDONTWRITEBYTECODE: "1",
      PATH: path.join(packed, "bin") + path.delimiter + (process.env.PATH || "") }
  : {};
const token = crypto.randomBytes(24).toString("hex");

let core = null;
let win = null;
let origin = null;
let renderWin = null; // hidden window that draws export frames
let quitting = false;

function startCore() {
  return new Promise((resolve, reject) => {
    if (!fs.existsSync(python)) {
      return reject(new Error(`Core environment not found (${python}).\nRun "npm run setup" first.`));
    }
    if (!fs.existsSync(path.join(root, "app", "ui", "dist", "index.html"))) {
      return reject(new Error('Interface is not built.\nRun "npm run setup" first.'));
    }
    core = spawn(python, ["-m", "addmixer", "--exit-on-stdin-close"], {
      cwd: coreDir,
      env: { ...process.env, ...coreEnv, ADDMIXER_TOKEN: token, PYTHONUNBUFFERED: "1" },
      stdio: ["pipe", "pipe", "pipe"],
    });
    let out = "";
    let err = "";
    const timer = setTimeout(() => reject(new Error("The core did not start within 60 s.\n" + err.slice(-800))), 60000);
    core.stdout.on("data", (chunk) => {
      out += chunk.toString();
      const m = out.match(/ADDMIXER_READY (\{.*\})/);
      if (m) {
        clearTimeout(timer);
        resolve(JSON.parse(m[1]).port);
      }
    });
    core.stderr.on("data", (chunk) => {
      err = (err + chunk.toString()).slice(-4000);
    });
    core.on("error", (e) => {
      clearTimeout(timer);
      reject(e);
    });
    core.on("exit", (code) => {
      clearTimeout(timer);
      core = null;
      if (quitting) return;
      reject(new Error(`The core stopped (code ${code}).\n${err.slice(-800)}`));
      if (win) {
        dialog.showErrorBox("add-mixer", `The core stopped unexpectedly (code ${code}).\n\n${err.slice(-800)}`);
        app.quit();
      }
    });
  });
}

function stopCore() {
  quitting = true;
  if (core) {
    try {
      core.stdin.end(); // the core exits when its stdin closes, and stops its modules
    } catch {}
    const proc = core;
    setTimeout(() => proc.kill(), 4000).unref();
  }
}

async function createWindow() {
  let port;
  try {
    port = await startCore();
  } catch (e) {
    dialog.showErrorBox("add-mixer", String(e.message || e));
    app.quit();
    return;
  }
  win = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 960,
    minHeight: 600,
    title: "add-mixer",
    autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, "preload.cjs"), contextIsolation: true, nodeIntegration: false },
  });
  origin = `http://127.0.0.1:${port}`;
  // System fonts in the editor's font list.
  win.webContents.session.setPermissionCheckHandler((_wc, permission) => permission === "local-fonts" || undefined);
  win.webContents.session.setPermissionRequestHandler((_wc, permission, done) => done(permission === "local-fonts"));
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url) && !url.startsWith(origin)) shell.openExternal(url);
    return { action: "deny" };
  });
  win.webContents.on("will-navigate", (event, url) => {
    if (!url.startsWith(origin)) event.preventDefault();
  });
  win.on("closed", () => {
    win = null;
    if (renderWin && !renderWin.isDestroyed()) renderWin.destroy();
  });
  await win.loadURL(`${origin}/?token=${token}`);
}

ipcMain.handle("pick-folder", async (_event, title) => {
  const r = await dialog.showOpenDialog(win, { title, properties: ["openDirectory", "createDirectory"] });
  return r.canceled ? null : r.filePaths[0];
});

// Export frame: the same Chromium that shows the preview draws the page at its exact size, with transparency.
// Device metrics are set through the DevTools protocol, so the size does not depend on the screen.
let renderQueue = Promise.resolve();
async function renderImage({ query, width, height }) {
  if (!renderWin || renderWin.isDestroyed()) {
    renderWin = new BrowserWindow({ width: 800, height: 600, show: false, transparent: true, frame: false,
      webPreferences: { offscreen: true, contextIsolation: true, nodeIntegration: false } });
  }
  const wc = renderWin.webContents;
  await wc.loadURL(`${origin}/?render=1&token=${token}&${query}`);
  // Attached after loading: a navigation can replace the page the debugger was attached to.
  const dbg = wc.debugger;
  if (!dbg.isAttached()) dbg.attach("1.3");
  await dbg.sendCommand("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
  await dbg.sendCommand("Emulation.setDefaultBackgroundColorOverride", { color: { r: 0, g: 0, b: 0, a: 0 } });
  const started = Date.now();
  for (;;) {
    const state = await wc.executeJavaScript("window.__renderError ? 'error:' + window.__renderError : !!window.__renderReady");
    if (state === true) break;
    if (typeof state === "string") throw new Error(state);
    if (Date.now() - started > 30000) throw new Error("render timeout");
    await new Promise((r) => setTimeout(r, 50));
  }
  await wc.executeJavaScript("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))");
  const shot = await dbg.sendCommand("Page.captureScreenshot", { format: "png", fromSurface: true });
  return Buffer.from(shot.data, "base64");
}
// Video export: one hidden page draws the whole timeline; for every frame the page is told the time,
// draws it, and the frame is saved as a PNG with transparency into the folder the core prepared.
async function renderFrames(sender, { query, width, height, fps, frames, dir }) {
  if (!renderWin || renderWin.isDestroyed()) {
    renderWin = new BrowserWindow({ width: 800, height: 600, show: false, transparent: true, frame: false,
      webPreferences: { offscreen: true, contextIsolation: true, nodeIntegration: false } });
  }
  const wc = renderWin.webContents;
  await wc.loadURL(`${origin}/?render=frames&token=${token}&${query}`);
  const dbg = wc.debugger;
  if (!dbg.isAttached()) dbg.attach("1.3");
  await dbg.sendCommand("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
  await dbg.sendCommand("Emulation.setDefaultBackgroundColorOverride", { color: { r: 0, g: 0, b: 0, a: 0 } });
  const started = Date.now();
  for (;;) {
    const state = await wc.executeJavaScript("window.__renderError ? 'error:' + window.__renderError : !!window.__renderReady");
    if (state === true) break;
    if (typeof state === "string") throw new Error(state);
    if (Date.now() - started > 30000) throw new Error("render timeout");
    await new Promise((r) => setTimeout(r, 50));
  }
  for (let i = 0; i < frames; i++) {
    await wc.executeJavaScript(`window.__setTime(${i / fps})`);
    const shot = await dbg.sendCommand("Page.captureScreenshot", { format: "png", fromSurface: true });
    await fs.promises.writeFile(path.join(dir, String(i + 1).padStart(5, "0") + ".png"), Buffer.from(shot.data, "base64"));
    if (i % 5 === 0 || i === frames - 1) sender.send("render-progress", { done: i + 1, total: frames });
  }
  return frames;
}
ipcMain.handle("render-frames", (event, args) => {
  const run = renderQueue.then(() => renderFrames(event.sender, args));
  renderQueue = run.catch(() => undefined);
  return run;
});

ipcMain.handle("render-image", (_event, args) => {
  const run = renderQueue.then(() => renderImage(args));
  renderQueue = run.catch(() => undefined); // one frame at a time
  return run;
});
ipcMain.handle("show-file", (_event, file) => shell.showItemInFolder(file));

// Preview = result: the window shows the same sRGB values that go into the exported file,
// instead of converting them to the monitor's colour profile.
app.commandLine.appendSwitch("force-color-profile", "srgb");

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (win) {
      if (win.isMinimized()) win.restore();
      win.focus();
    }
  });
  app.whenReady().then(createWindow);
  app.on("window-all-closed", () => app.quit());
  app.on("before-quit", stopCore);
}
