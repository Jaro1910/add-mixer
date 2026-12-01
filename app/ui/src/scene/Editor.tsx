// The editor (SPEC 12): layers, text, moving, rotating, resizing, PNG mask, logo as watermark or as mask.
// Every change goes through `change`, which records it for undo/redo and saves the working copy.
import { applyPatches, enablePatches, produceWithPatches } from "immer";
import type { Patch } from "immer";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import Moveable from "react-moveable";
import { api, fileUrl, uploadBytes } from "../api";
import { useStore } from "../store";
import { BUNDLED_FONTS } from "./fonts";
import { Scene, sizeOf } from "./Scene";
import type { Box, Layer, LayerStyle, Page, SceneDoc, SubtitleLine } from "./Scene";

interface Timeline {
  duration: number; scenes: { id: string; start: number; duration: number; clips: Record<string, string>; voice: string | null }[];
  subtitles: Record<string, SubtitleLine[]>; music: string | null; proxies: Record<string, string>;
}

enablePatches();
interface Step { redo: Patch[]; undo: Patch[] }
interface Draft { doc: SceneDoc; outdated: boolean; history?: { past: Step[]; future: Step[] } }
const FALLBACK_FONTS = [...BUNDLED_FONTS, "sans-serif", "serif", "monospace", "Arial", "Helvetica", "Times New Roman", "Georgia", "Verdana", "DejaVu Sans", "Liberation Sans"];
const HISTORY_LIMIT = 200;

export function useSystemFonts(): string[] {
  const [fonts, setFonts] = useState<string[]>(FALLBACK_FONTS);
  useEffect(() => {
    const q = (window as any).queryLocalFonts;
    if (typeof q !== "function") return;
    q().then((list: { family: string }[]) => {
      const names = Array.from(new Set(list.map((f) => f.family))).sort((a, b) => a.localeCompare(b));
      if (names.length) setFonts([...BUNDLED_FONTS, "sans-serif", "serif", "monospace", ...names]);
    }).catch(() => undefined);
  }, []);
  return fonts;
}

/** The box after pulling a handle by `dist` (in page pixels): the opposite corner or edge stays where it was,
 *  also when the layer is rotated. */
function resized(start: Box, dist: number[], direction: number[]): Box {
  const w = Math.max(4, start.w + dist[0]);
  const h = Math.max(4, start.h + dist[1]);
  const r = (start.rotation * Math.PI) / 180;
  const rot = (x: number, y: number) => [x * Math.cos(r) - y * Math.sin(r), x * Math.sin(r) + y * Math.cos(r)];
  const [ax0, ay0] = rot((-direction[0] * start.w) / 2, (-direction[1] * start.h) / 2);
  const [ax1, ay1] = rot((-direction[0] * w) / 2, (-direction[1] * h) / 2);
  const cx = start.x + start.w / 2 + ax0 - ax1;
  const cy = start.y + start.h / 2 + ay0 - ay1;
  return { ...start, x: cx - w / 2, y: cy - h / 2, w, h };
}

const num = (v: string, fallback = 0) => (Number.isFinite(Number(v)) && v.trim() !== "" ? Number(v) : fallback);

export default function Editor({ pid, cardId, onSnapshot, busy }: { pid: string; cardId: string; onSnapshot: () => void; busy: boolean }) {
  const { t, i18n } = useTranslation();
  const { guard } = useStore();
  const [doc, setDoc] = useState<SceneDoc | null>(null);
  const [outdated, setOutdated] = useState(false);
  const [past, setPast] = useState<Step[]>([]);
  const [future, setFuture] = useState<Step[]>([]);
  const [pageId, setPageId] = useState("");
  const [size, setSize] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [live, setLive] = useState<Box | null>(null); // the box while it is being dragged
  const [saved, setSaved] = useState(true);
  const [zoom, setZoom] = useState(0.4);
  const stage = useRef<HTMLDivElement>(null);
  const resizeStart = useRef<Box | null>(null);
  const [target, setTarget] = useState<HTMLElement | null>(null);
  const fonts = useSystemFonts();
  // Effects are chosen here, per scene: the script carries a suggestion, the user sees it on the scene and decides (SPEC 10).
  const [effects, setEffects] = useState<{ id: string; name: Record<string, string>; group: string }[]>([]);
  const loadEffects = useCallback(() => void api<{ effects: typeof effects }>("GET", "/presets").then((d) => setEffects(d.effects)).catch(() => undefined), []);
  useEffect(loadEffects, [loadEffects]);
  const [fxClock, setFxClock] = useState(0);
  // Timeline: when every scene starts and how long it lasts (from the voice-over), and playback of the preview.
  const [tl, setTl] = useState<Timeline | null>(null);
  const [clock, setClock] = useState<number | null>(null);    // null = editing a still page; a number = playing
  const sound = useRef<HTMLAudioElement[]>([]);
  const playing = useRef(false);
  const loadTimeline = useCallback(() => void api<Timeline>("GET", `/projects/${pid}/cards/${cardId}/timeline`).then(setTl).catch(() => setTl(null)), [pid, cardId]);
  const stop = useCallback(() => { playing.current = false; sound.current.forEach((a) => a.pause()); sound.current = []; setClock(null); }, []);
  useEffect(() => stop, [stop]);
  const play = async () => {
    await save();
    const fresh = await api<Timeline>("GET", `/projects/${pid}/cards/${cardId}/timeline`).catch(() => null);
    if (!fresh) return;
    setTl(fresh); setSelected(null);
    const from = fresh.scenes.find((s) => s.id === pageId)?.start ?? 0;
    const started = performance.now() - from * 1000;
    // the sound of the preview: every scene's voice-over at its start, the music under it
    sound.current = fresh.scenes.filter((s) => s.voice && s.start >= from - 0.01).map((s) => {
      const a = new Audio(fileUrl(pid, s.voice!));
      window.setTimeout(() => { if (sound.current.includes(a)) void a.play().catch(() => undefined); }, (s.start - from) * 1000);
      return a;
    });
    if (fresh.music) { const m = new Audio(fileUrl(pid, fresh.music)); m.volume = 0.25; m.loop = true; sound.current.push(m); void m.play().catch(() => undefined); }
    const tick = () => {
      if (!playing.current) return;   // stopped
      const t = (performance.now() - started) / 1000;
      if (t >= fresh.duration) { stop(); return; }
      setClock(t);
      const sc = fresh.scenes.find((s) => t < s.start + s.duration) ?? fresh.scenes[fresh.scenes.length - 1];
      setPageId(sc.id);
      requestAnimationFrame(tick);
    };
    playing.current = true;
    setClock(from);
    requestAnimationFrame(tick);
  };
  const url = useCallback((p: string) => fileUrl(pid, p), [pid]);
  const state = useRef({ doc, past, future });
  state.current = { doc, past, future };

  const load = useCallback((d?: Draft) => {
    if (!d) return;
    setDoc(d.doc); setOutdated(d.outdated);
    setPast(d.history?.past ?? []); setFuture(d.history?.future ?? []);
    setPageId((p) => (d.doc.pages.some((x) => x.id === p) ? p : d.doc.pages[0]?.id ?? ""));
    setSize((s) => (d.doc.sizes.includes(s) ? s : d.doc.sizes[0] ?? ""));
    setSaved(true);
  }, []);
  useEffect(() => { void guard(() => api<Draft>("GET", `/projects/${pid}/cards/${cardId}/draft`)).then(load); }, [pid, cardId, guard, load]);
  useEffect(() => { if (doc) loadTimeline(); }, [doc === null, loadTimeline]); // eslint-disable-line react-hooks/exhaustive-deps

  // Saving: a moment after the last change, and when the editor is left.
  const timer = useRef<number | undefined>(undefined);
  const save = useCallback(async () => {
    window.clearTimeout(timer.current);
    const s = state.current;
    if (!s.doc) return;
    await api("PUT", `/projects/${pid}/cards/${cardId}/draft`, { doc: s.doc, history: { past: s.past.slice(-HISTORY_LIMIT), future: s.future } }).then(() => setSaved(true)).catch(() => undefined);
  }, [pid, cardId]);
  const touch = useCallback(() => { setSaved(false); window.clearTimeout(timer.current); timer.current = window.setTimeout(() => void save(), 500); }, [save]);
  useEffect(() => () => { if (timer.current !== undefined) void save(); }, [save]);

  const change = useCallback((recipe: (d: SceneDoc) => void) => {
    const cur = state.current.doc;
    if (!cur) return;
    const [next, redo, undo] = produceWithPatches(cur, recipe);
    if (redo.length === 0) return;
    setDoc(next); setPast((p) => [...p.slice(-HISTORY_LIMIT + 1), { redo, undo }]); setFuture([]); touch();
  }, [touch]);
  const undo = useCallback(() => {
    const { doc: cur, past: p } = state.current;
    if (!cur || p.length === 0) return;
    const step = p[p.length - 1];
    setDoc(applyPatches(cur, step.undo)); setPast(p.slice(0, -1)); setFuture((f) => [step, ...f]); touch();
  }, [touch]);
  const redo = useCallback(() => {
    const { doc: cur, future: f } = state.current;
    if (!cur || f.length === 0) return;
    const step = f[0];
    setDoc(applyPatches(cur, step.redo)); setFuture(f.slice(1)); setPast((p) => [...p, step]); touch();
  }, [touch]);

  const page = doc?.pages.find((p) => p.id === pageId) ?? null;
  const layer = page?.layers.find((l) => l.id === selected) ?? null;
  const box = layer?.box[size] ?? null;
  const dims = size ? sizeOf(size) : { w: 1, h: 1 };
  const editLayer = (recipe: (l: Layer) => void) => change((d) => { const l = d.pages.find((p) => p.id === pageId)?.layers.find((x) => x.id === selected); if (l) recipe(l); });
  const editBox = (patch: Partial<Box>) => editLayer((l) => { Object.assign(l.box[size], patch); });
  const editStyle = (patch: Partial<LayerStyle>) => editLayer((l) => { Object.assign(l.style, patch); });
  const editPage = (recipe: (p: Page) => void) => change((d) => { const p = d.pages.find((x) => x.id === pageId); if (p) recipe(p); });

  // Fit the page into the visible area.
  useEffect(() => {
    const el = stage.current;
    if (!el || !size) return;
    const fit = () => setZoom(Math.max(0.05, Math.min(1, (el.clientWidth - 48) / dims.w, (el.clientHeight - 48) / dims.h)));
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [size, dims.w, dims.h, doc !== null]);

  useEffect(() => {
    setTarget(selected && stage.current ? stage.current.querySelector<HTMLElement>(`[data-layer="${CSS.escape(selected)}"]`) : null);
  }, [selected, pageId, size, doc]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      const typing = el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT";
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); if (e.shiftKey) redo(); else undo(); return; }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") { e.preventDefault(); redo(); return; }
      if (typing || !selected || !box) return;
      if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); editPage((p) => { p.layers = p.layers.filter((l) => l.id !== selected); }); setSelected(null); }
      const step = e.shiftKey ? 10 : 1;
      const move = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key];
      if (move) { e.preventDefault(); editBox({ x: box.x + move[0], y: box.y + move[1] }); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const shown = useMemo(() => {
    if (!doc || !live || !selected) return doc;
    return { ...doc, pages: doc.pages.map((p) => (p.id !== pageId ? p : { ...p, layers: p.layers.map((l) => (l.id !== selected ? l : { ...l, box: { ...l.box, [size]: live } })) })) };
  }, [doc, live, selected, pageId, size]);

  const nowScene = tl?.scenes.find((s) => s.id === pageId) ?? null;
  const moment = clock !== null && nowScene ? { time: clock - nowScene.start, duration: nowScene.duration, clock, fps: 30 } : null;
  const subtitle = clock !== null ? (tl?.subtitles[size] ?? []).find((l) => clock >= l.start && clock < l.end) ?? null : null;
  const clip = nowScene?.clips[size] ?? null;
  const clipUrl = clip ? fileUrl(pid, tl?.proxies[clip] ?? clip) : null;
  useEffect(() => {   // the clip of a playing scene follows the clock
    const v = stage.current?.querySelector<HTMLVideoElement>("video[data-clip]");
    if (!v || !moment) return;
    if (Math.abs(v.currentTime - moment.time) > 0.25) v.currentTime = Math.max(0, moment.time);
  });

  const hasEffect = Boolean(page?.effect);
  useEffect(() => {   // a chosen effect moves on the still page, so it can be judged without playing the whole ad
    if (!hasEffect || clock !== null) return;
    let alive = true;
    const started = performance.now();
    const tick = () => { if (!alive) return; setFxClock((performance.now() - started) / 1000); requestAnimationFrame(tick); };
    requestAnimationFrame(tick);
    return () => { alive = false; };
  }, [hasEffect, clock === null, pageId]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!doc || !page || !size) return <p className="muted">{t("app.loading")}</p>;

  const newId = () => Math.random().toString(16).slice(2, 10);
  const boxes = (make: (w: number, h: number) => Box) => Object.fromEntries(doc.sizes.map((s) => { const d = sizeOf(s); return [s, make(d.w, d.h)]; }));
  const addLayer = (l: Layer) => { editPage((p) => { p.layers.push(l); }); setSelected(l.id); };
  const addText = () => addLayer({ id: newId(), type: "text", name: t("editor.text"), text: t("editor.newText"),
    style: { fontFamily: "sans-serif", fontWeight: 700, color: "#ffffff", align: "center", valign: "middle", lineHeight: 1.15, letterSpacing: 0, stroke: { color: "#000000", width: 0 }, glow: { color: "#000000", blur: 0 }, opacity: 1 },
    box: boxes((w, h) => ({ x: Math.round(w * 0.1), y: Math.round(h * 0.4), w: Math.round(w * 0.8), h: Math.round(h * 0.2), rotation: 0, fontSize: Math.max(10, Math.round(Math.min(w, h) * 0.08)) })) });
  const addShape = () => addLayer({ id: newId(), type: "shape", name: t("editor.shape"), shape: "rect", style: { fill: "#0b63ce", radius: 0, opacity: 1 },
    box: boxes((w, h) => ({ x: Math.round(w * 0.2), y: Math.round(h * 0.4), w: Math.round(w * 0.6), h: Math.round(h * 0.2), rotation: 0 })) });
  const pickFile = (done: (path: string, name: string) => void) => {
    const input = document.createElement("input");
    input.type = "file"; input.accept = ".png,.jpg,.jpeg,.webp,.gif,.svg";
    input.onchange = async () => {
      const f = input.files?.[0];
      if (!f) return;
      const r = await guard(() => uploadBytes<{ path: string; name: string }>(`/projects/${pid}/assets?name=${encodeURIComponent(f.name)}`, f));
      if (r) done(r.path, r.name);
    };
    input.click();
  };
  const pickVideo = (done: (path: string) => void) => {
    const input = document.createElement("input");
    input.type = "file"; input.accept = ".mp4,.mov,.mkv,.webm,.avi,.m4v";
    input.onchange = async () => {
      const f = input.files?.[0];
      if (!f) return;
      const r = await guard(() => uploadBytes<{ path: string }>(`/projects/${pid}/assets?name=${encodeURIComponent(f.name)}`, f));
      if (r) done(r.path);
    };
    input.click();
  };
  const addOwnEffect = () => {
    const input = document.createElement("input");
    input.type = "file"; input.accept = ".webm,.mov,.mp4,.gif,.png,.apng,.webp";
    input.onchange = async () => {
      const f = input.files?.[0];
      if (!f) return;
      const q = new URLSearchParams({ name: f.name.replace(/\.[^.]+$/, ""), file: f.name });
      const added = await guard(() => uploadBytes<{ id: string }>(`/effects?${q.toString()}`, f));
      if (added) { loadEffects(); editPage((p) => { p.effect = added.id; }); }
    };
    input.click();
  };
  const addImage = (logo: boolean) => pickFile((path, name) => addLayer({ id: newId(), type: "image", name: logo ? "Logo" : name, src: path, fit: "contain", watermark: logo, style: { opacity: logo ? 0.9 : 1 },
    box: boxes((w, h) => { const side = Math.round(Math.min(w, h) * (logo ? 0.18 : 0.5)); const m = Math.round(Math.min(w, h) * 0.04); return logo ? { x: w - side - m, y: m, w: side, h: side, rotation: 0 } : { x: Math.round((w - side) / 2), y: Math.round((h - side) / 2), w: side, h: side, rotation: 0 }; }) }));
  const onAllPages = () => layer && change((d) => { for (const p of d.pages) { const i = p.layers.findIndex((l) => l.id === layer.id); const copy = JSON.parse(JSON.stringify(layer)) as Layer; if (i >= 0) p.layers[i] = copy; else p.layers.push(copy); } });
  const moveLayer = (id: string, by: number) => editPage((p) => { const i = p.layers.findIndex((l) => l.id === id); const j = i + by; if (i < 0 || j < 0 || j >= p.layers.length) return; [p.layers[i], p.layers[j]] = [p.layers[j], p.layers[i]]; });
  const rebuild = () => { if (window.confirm(t("editor.rebuildConfirm"))) void guard(() => api<Draft>("POST", `/projects/${pid}/cards/${cardId}/draft/rebuild`)).then(load); };
  const snapshot = async () => { await save(); onSnapshot(); };
  const commitLive = () => { if (live) { const b = live; setLive(null); editBox({ x: Math.round(b.x), y: Math.round(b.y), w: Math.round(b.w), h: Math.round(b.h), rotation: Math.round(b.rotation * 10) / 10 }); } };

  return (
    <div className="editor">
      <div className="editor-bar">
        <div className="tabs">{doc.pages.map((p, i) => <button key={p.id} className={p.id === pageId ? "selected" : ""} onClick={() => { setPageId(p.id); setSelected(null); }}>{t("field.scene", { n: i + 1 })}</button>)}</div>
        <div className="tabs">{doc.sizes.map((s) => <button key={s} className={s === size ? "selected" : ""} onClick={() => setSize(s)}>{s.replace("x", "×")}</button>)}</div>
        <span className="grow" />
        <label className="inline">{t("editor.subtitleStyle")}
          <select value={doc.subtitleStyle ?? "line"} onChange={(e) => change((d) => { d.subtitleStyle = e.target.value as SceneDoc["subtitleStyle"]; })}>
            {["line", "highlight", "word"].map((x) => <option key={x} value={x}>{t(`editor.subtitles.${x}`)}</option>)}
          </select>
        </label>
        <label className="inline">{t("editor.transition")}
          <select value={doc.transition ?? "cut"} onChange={(e) => change((d) => { d.transition = e.target.value; })}>
            {["cut", "fade", "slide"].map((x) => <option key={x} value={x}>{t(`editor.transitions.${x}`)}</option>)}
          </select>
        </label>
        <button onClick={undo} disabled={past.length === 0} title="Ctrl+Z">{t("editor.undo")}</button>
        <button onClick={redo} disabled={future.length === 0} title="Ctrl+Shift+Z">{t("editor.redo")}</button>
        <span className="muted small">{saved ? t("editor.saved") : t("editor.saving")}</span>
        <button className="primary" disabled={busy || outdated} onClick={() => void snapshot()}>{t("editor.snapshot")}</button>
      </div>
      {tl && tl.duration > 0 && (
        <div className="timeline">
          <button className="primary" onClick={() => (clock === null ? void play() : stop())}>{clock === null ? "▶" : "■"}</button>
          <div className="track">
            {tl.scenes.map((sc, i) => (
              <button key={sc.id} className={`clip ${sc.id === pageId ? "selected" : ""}`} style={{ width: `${(sc.duration / tl.duration) * 100}%` }}
                onClick={() => { stop(); setPageId(sc.id); setSelected(null); }} title={`${sc.duration.toFixed(1)} s`}>
                {i + 1}{Object.keys(sc.clips).length > 0 ? " ▸" : ""} <span className="muted small">{sc.duration.toFixed(1)} s</span>
              </button>
            ))}
            {clock !== null && <div className="playhead" style={{ left: `${(clock / tl.duration) * 100}%` }} />}
          </div>
          <span className="muted small">{(clock ?? nowScene?.start ?? 0).toFixed(1)} / {tl.duration.toFixed(1)} s</span>
        </div>
      )}
      {outdated && <div className="note warn">{t("editor.outdated")} <button onClick={rebuild}>{t("editor.rebuild")}</button></div>}
      <div className="editor-body">
        <div className="stage" ref={stage} onMouseDown={(e) => { if (e.target === e.currentTarget) setSelected(null); }}>
          <div className="stage-page" style={{ width: dims.w * zoom, height: dims.h * zoom }}>
            <div style={{ transform: `scale(${zoom})`, transformOrigin: "0 0", width: dims.w, height: dims.h }}
              onMouseDown={(e) => { const el = (e.target as HTMLElement).closest<HTMLElement>("[data-layer]"); setSelected(el ? el.dataset.layer! : null); }}>
              <Scene doc={shown!} pageId={pageId} size={size} url={url} moment={moment ?? undefined} subtitle={subtitle} clipUrl={clipUrl} effectTime={moment ? undefined : fxClock} />
            </div>
          </div>
          {target && box && (
            <Moveable target={target} draggable resizable rotatable origin={false} keepRatio={false} throttleDrag={0} throttleResize={0} throttleRotate={0}
              onDrag={(e) => setLive({ ...(live ?? box), x: e.left, y: e.top })}
              onResizeStart={() => { resizeStart.current = { ...box }; }}
              onResize={(e) => setLive(resized(resizeStart.current ?? box, e.dist, e.direction))}
              onRotate={(e) => setLive({ ...(live ?? box), rotation: e.rotation })}
              onDragEnd={commitLive} onResizeEnd={commitLive} onRotateEnd={commitLive} />
          )}
        </div>
        <aside className="editor-side">
          <section>
            <h3>{t("editor.layers")}</h3>
            <div className="row wrap">
              <button onClick={addText}>+ {t("editor.text")}</button>
              <button onClick={() => addImage(false)}>+ {t("editor.image")}</button>
              <button onClick={addShape}>+ {t("editor.shape")}</button>
              <button onClick={() => addImage(true)}>+ {t("editor.logo")}</button>
            </div>
            <ul className="layer-list">
              {[...page.layers].reverse().map((l) => (
                <li key={l.id} className={l.id === selected ? "selected" : ""} onClick={() => setSelected(l.id)}>
                  <span className="grow name">{l.type === "text" ? (l.text ?? "").slice(0, 28) || l.name : l.name}</span>
                  <button title={t("editor.up")} onClick={(e) => { e.stopPropagation(); moveLayer(l.id, 1); }}>↑</button>
                  <button title={t("editor.down")} onClick={(e) => { e.stopPropagation(); moveLayer(l.id, -1); }}>↓</button>
                  <button title={t("editor.hide")} onClick={(e) => { e.stopPropagation(); change((d) => { const x = d.pages.find((p) => p.id === pageId)!.layers.find((y) => y.id === l.id)!; x.box[size].hidden = !x.box[size].hidden; }); }}>{l.box[size]?.hidden ? "○" : "●"}</button>
                </li>
              ))}
            </ul>
            <label className="inline">{t("editor.background")}<input type="color" value={page.background} onChange={(e) => editPage((p) => { p.background = e.target.value; })} /></label>
            <label>{t("editor.effect")}
              <select value={page.effect ?? ""} onChange={(e) => editPage((p) => { p.effect = e.target.value || null; })}>
                <option value="">{t("editor.noEffect")}</option>
                {effects.map((x) => <option key={x.id} value={x.id}>{x.name[i18n.language.slice(0, 2)] ?? x.name.en ?? x.id}</option>)}
              </select>
            </label>
            {(page as any).effectWhy && page.effect && <div className="muted small">{t("editor.effectWhy")} {(page as any).effectWhy}</div>}
            <div className="row wrap">
              <button onClick={addOwnEffect}>{t("editor.ownEffect")}</button>
            </div>
            <div className="row wrap">
              <button onClick={() => pickVideo((path) => { editPage((p) => { p.ownClip = path; }); window.setTimeout(loadTimeline, 800); })}>{t("editor.ownClip")}</button>
              {page.ownClip && <button onClick={() => { editPage((p) => { p.ownClip = null; }); window.setTimeout(loadTimeline, 800); }}>{t("editor.ownClipRemove")}</button>}
            </div>
          </section>
          {layer && box && (
            <section className="props">
              <h3>{layer.name}</h3>
              <div className="grid4">
                {(["x", "y", "w", "h"] as const).map((k) => <label key={k}>{k.toUpperCase()}<input inputMode="numeric" value={Math.round(box[k])} onChange={(e) => editBox({ [k]: num(e.target.value, box[k]) })} /></label>)}
              </div>
              <div className="grid4">
                <label>{t("editor.rotation")}<input inputMode="numeric" value={box.rotation} onChange={(e) => editBox({ rotation: num(e.target.value) })} /></label>
                <label>{t("editor.opacity")}<input type="range" min={0} max={1} step={0.01} value={layer.style.opacity ?? 1} onChange={(e) => editStyle({ opacity: Number(e.target.value) })} /></label>
              </div>
              {layer.type === "text" && (
                <>
                  <label>{t("editor.text")}<textarea rows={3} value={layer.text ?? ""} onChange={(e) => editLayer((l) => { l.text = e.target.value; })} /></label>
                  <label>{t("editor.font")}
                    <select value={layer.style.fontFamily ?? "sans-serif"} onChange={(e) => editStyle({ fontFamily: e.target.value })}>
                      {(fonts.includes(layer.style.fontFamily ?? "sans-serif") ? fonts : [layer.style.fontFamily!, ...fonts]).map((f) => <option key={f} value={f}>{f}</option>)}
                    </select>
                  </label>
                  <p className="muted small">{t("editor.fontLicence")}</p>
                  <div className="grid4">
                    <label>{t("editor.size")}<input inputMode="numeric" value={box.fontSize ?? 48} onChange={(e) => editBox({ fontSize: Math.max(4, num(e.target.value, 48)) })} /></label>
                    <label>{t("editor.weight")}<select value={layer.style.fontWeight ?? 400} onChange={(e) => editStyle({ fontWeight: Number(e.target.value) })}>{[300, 400, 500, 600, 700, 800, 900].map((w) => <option key={w} value={w}>{w}</option>)}</select></label>
                    <label>{t("editor.color")}<input type="color" value={layer.style.color ?? "#ffffff"} onChange={(e) => editStyle({ color: e.target.value })} /></label>
                    <label>{t("editor.lineHeight")}<input inputMode="decimal" value={layer.style.lineHeight ?? 1.15} onChange={(e) => editStyle({ lineHeight: num(e.target.value, 1.15) })} /></label>
                  </div>
                  <div className="row wrap">
                    <label className="check"><input type="checkbox" checked={Boolean(layer.style.italic)} onChange={(e) => editStyle({ italic: e.target.checked })} />{t("editor.italic")}</label>
                    <label className="check"><input type="checkbox" checked={Boolean(layer.style.underline)} onChange={(e) => editStyle({ underline: e.target.checked })} />{t("editor.underline")}</label>
                    <select value={layer.style.align ?? "center"} onChange={(e) => editStyle({ align: e.target.value as LayerStyle["align"] })}>{["left", "center", "right"].map((a) => <option key={a} value={a}>{t(`editor.align.${a}`)}</option>)}</select>
                    <select value={layer.style.valign ?? "middle"} onChange={(e) => editStyle({ valign: e.target.value as LayerStyle["valign"] })}>{["top", "middle", "bottom"].map((a) => <option key={a} value={a}>{t(`editor.valign.${a}`)}</option>)}</select>
                  </div>
                  <div className="grid4">
                    <label>{t("editor.stroke")}<input type="color" value={layer.style.stroke?.color ?? "#000000"} onChange={(e) => editStyle({ stroke: { color: e.target.value, width: layer.style.stroke?.width ?? 0.05 } })} /></label>
                    <label>{t("editor.strokeWidth")}<input type="range" min={0} max={0.2} step={0.005} value={layer.style.stroke?.width ?? 0} onChange={(e) => editStyle({ stroke: { color: layer.style.stroke?.color ?? "#000000", width: Number(e.target.value) } })} /></label>
                    <label>{t("editor.glow")}<input type="color" value={layer.style.glow?.color ?? "#000000"} onChange={(e) => editStyle({ glow: { color: e.target.value, blur: layer.style.glow?.blur ?? 10 } })} /></label>
                    <label>{t("editor.glowSize")}<input type="range" min={0} max={80} step={1} value={layer.style.glow?.blur ?? 0} onChange={(e) => editStyle({ glow: { color: layer.style.glow?.color ?? "#000000", blur: Number(e.target.value) } })} /></label>
                  </div>
                </>
              )}
              {layer.type === "shape" && (
                <div className="grid4">
                  <label>{t("editor.fill")}<input type="color" value={layer.style.fill ?? "#ffffff"} onChange={(e) => editStyle({ fill: e.target.value })} /></label>
                  <label>{t("editor.kind")}<select value={layer.shape ?? "rect"} onChange={(e) => editLayer((l) => { l.shape = e.target.value as Layer["shape"]; })}><option value="rect">{t("editor.rect")}</option><option value="ellipse">{t("editor.ellipse")}</option></select></label>
                  <label>{t("editor.radius")}<input inputMode="numeric" value={layer.style.radius ?? 0} onChange={(e) => editStyle({ radius: Math.max(0, num(e.target.value)) })} /></label>
                </div>
              )}
              {layer.type === "image" && (
                <div className="row wrap">
                  <label className="inline">{t("editor.fit")}<select value={layer.fit ?? "cover"} onChange={(e) => editLayer((l) => { l.fit = e.target.value as Layer["fit"]; })}>{["cover", "contain", "fill"].map((f) => <option key={f} value={f}>{t(`editor.fits.${f}`)}</option>)}</select></label>
                  <button onClick={() => pickFile((path) => editLayer((l) => { l.src = path; delete l.srcBySize; }))}>{t("editor.replace")}</button>
                </div>
              )}
              {layer.type !== "text" && (
                <div className="row wrap">
                  <button onClick={() => pickFile((path) => editLayer((l) => { l.mask = { src: path }; }))}>{t("editor.maskPng")}</button>
                  {page.layers.some((l) => l.watermark && l.src && l.id !== layer.id) && <button onClick={() => { const logo = page.layers.find((l) => l.watermark && l.src)!; editLayer((l) => { l.mask = { src: logo.src! }; }); }}>{t("editor.maskLogo")}</button>}
                  {layer.mask && <button onClick={() => editLayer((l) => { l.mask = null; })}>{t("editor.maskRemove")}</button>}
                </div>
              )}
              <div className="row wrap">
                {doc.pages.length > 1 && <button onClick={onAllPages}>{t("editor.onAllScenes")}</button>}
                <button className="danger" onClick={() => { editPage((p) => { p.layers = p.layers.filter((l) => l.id !== layer.id); }); setSelected(null); }}>{t("editor.delete")}</button>
              </div>
            </section>
          )}
        </aside>
      </div>
    </div>
  );
}
