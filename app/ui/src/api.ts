// Talks to the Python core. The session token arrives once in the address and is kept for reloads.
const params = new URLSearchParams(window.location.search);
/** The address parameters the page was opened with (the address itself is cleaned below). */
export const initialParams = params;
const fromUrl = params.get("token");
if (fromUrl) {
  sessionStorage.setItem("addmixer-token", fromUrl);
  window.history.replaceState(null, "", window.location.pathname);
}
const token = sessionStorage.getItem("addmixer-token") ?? "";

export class ApiError extends Error {
  code: string;
  detail: string;
  params: Record<string, unknown>;
  constructor(code: string, detail = "", params: Record<string, unknown> = {}) {
    super(code);
    this.code = code;
    this.detail = detail;
    this.params = params;
  }
}

export async function api<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers: { "X-AddMixer-Token": token, ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError("network");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const e = data?.error;
    throw new ApiError(e?.code ?? "unknown", e?.detail ?? "", e?.params ?? {});
  }
  return data as T;
}

export async function uploadSource(projectId: string, file: File): Promise<import("./types").SourceEntry> {
  let res: Response;
  try {
    res = await fetch(`/api/projects/${projectId}/sources?name=${encodeURIComponent(file.name)}`, {
      method: "POST", headers: { "X-AddMixer-Token": token, "Content-Type": "application/octet-stream" }, body: file,
    });
  } catch {
    throw new ApiError("network");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(data?.error?.code ?? "unknown", data?.error?.detail ?? "", data?.error?.params ?? {});
  return data;
}

export async function uploadBytes<T>(path: string, body: Blob | ArrayBuffer | Uint8Array): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, { method: "POST", headers: { "X-AddMixer-Token": token, "Content-Type": "application/octet-stream" }, body: body as BodyInit });
  } catch {
    throw new ApiError("network");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(data?.error?.code ?? "unknown", data?.error?.detail ?? "", data?.error?.params ?? {});
  return data as T;
}

export function fileUrl(projectId: string, path: string): string {
  return `/api/projects/${projectId}/files/${path.split("/").map(encodeURIComponent).join("/")}?token=${token}`;
}

export function connectEvents(onEvent: (e: any) => void, onStatus: (connected: boolean) => void): () => void {
  let ws: WebSocket | null = null;
  let stopped = false;
  let timer: number | undefined;
  const open = () => {
    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${window.location.host}/api/events?token=${token}`);
    ws.onopen = () => onStatus(true);
    ws.onmessage = (m) => onEvent(JSON.parse(m.data));
    ws.onclose = () => {
      if (stopped) return;
      onStatus(false);
      timer = window.setTimeout(open, 1500);
    };
  };
  open();
  return () => {
    stopped = true;
    window.clearTimeout(timer);
    ws?.close();
  };
}

declare global {
  interface Window {
    addmixer?: {
      pickFolder: (title: string) => Promise<string | null>;
      renderImage?: (query: string, width: number, height: number) => Promise<Uint8Array>;
      showFile?: (path: string) => Promise<void>;
      renderFrames?: (args: { query: string; width: number; height: number; fps: number; frames: number; dir: string }, onProgress?: (p: { done: number; total: number }) => void) => Promise<number>;
    };
  }
}
