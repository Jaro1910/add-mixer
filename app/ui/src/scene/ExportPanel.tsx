// Export of static ads: every page in every size is drawn by the program's own Chromium, then saved
// in the chosen file formats (SPEC 12).
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, uploadBytes } from "../api";
import { useStore } from "../store";
import type { ProjectView } from "../types";
import type { SceneDoc } from "./Scene";
import { sizeOf } from "./Scene";

interface RenderPlan { fps: number; frames: number; sizes: { id: string; width: number; height: number; frames_dir: string }[] }

export default function ExportPanel({ pid, cardId, editorCard, editorVersion, disabled, video, quality: renderQuality }: {
  pid: string; cardId: string; editorCard: string; editorVersion: number | null; disabled: boolean;
  video?: boolean; quality?: string;
}) {
  const { t } = useTranslation();
  const { guard } = useStore();
  const [formats, setFormats] = useState<string[]>([video ? "mp4" : "png"]);
  const choices = video ? ["mp4", "webm", "gif"] : ["png", "jpg", "webp"];
  const [quality, setQuality] = useState(90);
  const [upscale, setUpscale] = useState(0);            // the upscale step of the Final card
  const canUpscale = renderQuality !== "preview" && Boolean(useStore.getState().modules?.active?.upscale);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const canRender = Boolean(video ? window.addmixer?.renderFrames : window.addmixer?.renderImage);

  // Video: the core prepares the timeline and the sound, the hidden window draws every frame, the core joins them.
  const runVideo = async () => {
    await guard(async () => {
      const plan = await api<RenderPlan>("POST", `/projects/${pid}/cards/${cardId}/render/start`, {});
      const total = plan.frames * plan.sizes.length;
      setProgress({ done: 0, total });
      try {
        for (let i = 0; i < plan.sizes.length; i++) {
          const s = plan.sizes[i];
          const query = new URLSearchParams({ project: pid, card: cardId, size: s.id }).toString();
          await window.addmixer!.renderFrames!({ query, width: s.width, height: s.height, fps: plan.fps, frames: plan.frames, dir: s.frames_dir },
            (p) => setProgress({ done: i * plan.frames + p.done, total }));
        }
        const view = await api<ProjectView>("POST", `/projects/${pid}/cards/${cardId}/render/commit`, { formats, quality: 90, upscale });
        useStore.setState({ project: view });
      } finally {
        setProgress(null);
      }
    });
  };

  const run = async () => {
    if (video) return runVideo();
    if (editorVersion === null) return;
    await guard(async () => {
      const v = await api<{ items: { data: SceneDoc }[] }>("GET", `/projects/${pid}/cards/${editorCard}/versions/${editorVersion}`);
      const doc = v.items[0].data;
      const jobs = doc.pages.flatMap((p) => doc.sizes.map((s) => ({ page: p.id, size: s })));
      await api("POST", `/projects/${pid}/cards/${cardId}/export/start`, {});
      setProgress({ done: 0, total: jobs.length });
      try {
        for (let i = 0; i < jobs.length; i++) {
          const { page, size } = jobs[i];
          const { w, h } = sizeOf(size);
          const query = new URLSearchParams({ project: pid, card: editorCard, version: String(editorVersion), page, size }).toString();
          const png = await window.addmixer!.renderImage!(query, w, h);
          await uploadBytes(`/projects/${pid}/cards/${cardId}/export/frame?page=${encodeURIComponent(page)}&size=${size}`, png);
          setProgress({ done: i + 1, total: jobs.length });
        }
        const view = await api<ProjectView>("POST", `/projects/${pid}/cards/${cardId}/export/commit`, { formats, quality, upscale });
        useStore.setState({ project: view });
      } finally {
        setProgress(null);
      }
    });
  };

  return (
    <div className="export-panel">
      {!canRender && <p className="note warn">{t("export.needsApp")}</p>}
      <div className="row wrap">
        <span>{t("export.formats")}</span>
        {choices.map((f) => (
          <label key={f} className={`chip ${formats.includes(f) ? "on" : ""}`}>
            <input type="checkbox" checked={formats.includes(f)} onChange={() => setFormats(formats.includes(f) ? formats.filter((x) => x !== f) : [...formats, f])} />
            {f.toUpperCase()}
          </label>
        ))}
        {!video && formats.some((f) => f !== "png") && <label className="inline">{t("export.quality")}<input className="short" inputMode="numeric" value={quality} onChange={(e) => setQuality(Math.max(1, Math.min(100, Number(e.target.value) || 90)))} /></label>}
      </div>
      {canUpscale && (
        <label className="inline">{t("export.upscale")}
          <select value={upscale} onChange={(e) => setUpscale(Number(e.target.value))}>
            <option value={0}>{t("export.upscaleNone")}</option>
            <option value={1.5}>×1.5</option>
            <option value={2}>×2</option>
          </select>
        </label>
      )}
      <div className="actions">
        <button className="primary" disabled={disabled || !canRender || formats.length === 0 || progress !== null || editorVersion === null} onClick={() => void run()}>{t(video ? (renderQuality === "preview" ? "export.runPreview" : "export.runVideo") : "export.run")}</button>
        {progress && <><div className="progress"><span style={{ width: `${Math.round((progress.done / progress.total) * 100)}%` }} /></div><span className="muted small">{progress.done} / {progress.total}</span></>}
      </div>
    </div>
  );
}
