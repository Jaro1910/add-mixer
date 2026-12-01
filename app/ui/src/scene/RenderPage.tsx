// The page the hidden export window opens: the scene and nothing else.
//   render=1       one page of a document in one size (static ads, preset thumbnails)
//   render=frames  the whole timeline of a video ad; the main process asks for one moment after another
import { useEffect, useState } from "react";
import { api, fileUrl } from "../api";
import { Scene, sizeOf } from "./Scene";
import type { SceneDoc, SubtitleLine } from "./Scene";

declare global { interface Window { __renderReady?: boolean; __renderError?: string; __setTime?: (t: number) => Promise<void> } }
interface Plan {
  fps: number; scale: number;
  timeline: { doc: SceneDoc; duration: number; scenes: { id: string; start: number; duration: number }[]; subtitles: Record<string, SubtitleLine[]> };
}

async function settled(): Promise<void> {
  const images = Array.from(document.images);
  await Promise.all(images.map((img) => (img.complete ? img.decode().catch(() => undefined)
    : new Promise((r) => { img.onload = img.onerror = () => r(undefined); }))));
  await document.fonts.ready;
  await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
}

export default function RenderPage({ query }: { query: URLSearchParams }) {
  const [doc, setDoc] = useState<SceneDoc | null>(null);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [clock, setClock] = useState(0);
  const frames = query.get("render") === "frames";
  const pid = query.get("project")!, card = query.get("card")!, version = query.get("version");
  const preset = query.get("preset");
  const size = query.get("size")!;
  const page = query.get("page") ?? "1";

  useEffect(() => {
    document.documentElement.style.background = "transparent";
    document.body.style.cssText = "margin:0;background:transparent;overflow:hidden";
    const fail = (e: any) => { window.__renderError = String(e?.code ?? e); };
    if (frames) { api<Plan>("GET", `/projects/${pid}/cards/${card}/render/plan`).then(setPlan).catch(fail); return; }
    const load = preset
      ? api<{ doc: SceneDoc }>("GET", `/presets/${preset}/sample?size=${size}`).then((d) => d.doc)
      : version
        ? api<{ items: { data: SceneDoc }[] }>("GET", `/projects/${pid}/cards/${card}/versions/${version}`).then((v) => v.items[0].data)
        : api<{ doc: SceneDoc }>("GET", `/projects/${pid}/cards/${card}/draft`).then((d) => d.doc);
    load.then(setDoc).catch(fail);
  }, [pid, card, version, preset, size, frames]);

  useEffect(() => {
    if (!doc && !plan) return;
    let alive = true;
    // The main process sets the moment, waits until it is drawn, then takes the frame.
    window.__setTime = async (t: number) => {
      setClock(t);
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      // the user's own effect is a video file: it is put at the same moment as the frame, looping
      await Promise.all(Array.from(document.querySelectorAll<HTMLVideoElement>("video.fx-own")).map((v) => new Promise<void>((done) => {
        const at = v.duration ? (t - Number(v.dataset.start ?? 0)) % v.duration : 0;
        if (!v.duration || Math.abs(v.currentTime - at) < 0.01) return done();
        v.onseeked = () => done();
        v.currentTime = Math.max(0, at);
      })));
      await settled();
    };
    void settled().then(() => { if (alive) window.__renderReady = true; });
    return () => { alive = false; };
  }, [doc, plan]);

  const url = (p: string) => fileUrl(pid, p);
  if (frames) {
    if (!plan) return null;
    const tl = plan.timeline;
    const scene = tl.scenes.find((s) => clock < s.start + s.duration) ?? tl.scenes[tl.scenes.length - 1];
    const line = (tl.subtitles[size] ?? []).find((l) => clock >= l.start && clock < l.end) ?? null;
    const { w, h } = sizeOf(size);
    return (
      <div style={{ width: Math.round(w * plan.scale), height: Math.round(h * plan.scale), overflow: "hidden" }}>
        <div style={{ transform: `scale(${plan.scale})`, transformOrigin: "0 0", width: w, height: h }}>
          <Scene doc={tl.doc} pageId={scene.id} size={size} url={url} hole subtitle={line}
            moment={{ time: clock - scene.start, duration: scene.duration, clock, fps: plan.fps }} />
        </div>
      </div>
    );
  }
  if (!doc) return null;
  return <Scene doc={doc} pageId={page} size={size} url={url} />;
}
