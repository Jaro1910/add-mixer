const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("addmixer", {
  pickFolder: (title) => ipcRenderer.invoke("pick-folder", title),
  // Draws one page of a document in a hidden window of exactly width x height and returns the PNG bytes.
  renderImage: (query, width, height) => ipcRenderer.invoke("render-image", { query, width, height }),
  showFile: (path) => ipcRenderer.invoke("show-file", path),
  // Draws every frame of a video ad into `dir` as PNG files; `onProgress` is told how far it is.
  renderFrames: (args, onProgress) => {
    const listener = (_event, p) => onProgress && onProgress(p);
    ipcRenderer.on("render-progress", listener);
    return ipcRenderer.invoke("render-frames", args).finally(() => ipcRenderer.removeListener("render-progress", listener));
  },
});
