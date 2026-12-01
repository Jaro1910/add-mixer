// The user's libraries: brand kits and LoRA files.
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api, uploadBytes } from "./api";
import { useLists } from "./Editors";
import { useSystemFonts } from "./scene/Editor";
import { errorText, text, useStore } from "./store";

interface Kit { id?: string; name: string; logo?: string | null; colors: string[]; fonts: string[]; tone: string; logo_opacity?: number }
interface Lora { id?: string; name: string; path: string; family: string; trigger_words: string; strength: number; exists?: boolean }
const emptyKit: Kit = { name: "", colors: [], fonts: [], tone: "" };   // no colours of its own: the theme keeps its colours
interface Voice { id: string; name: string }
const emptyLora: Lora = { name: "", path: "", family: "", trigger_words: "", strength: 1 };

export default function Library() {
  const { t } = useTranslation();
  const { guard, modules, jobs } = useStore();
  const [toolScale, setToolScale] = useState(2);
  const [toolJobId, setToolJobId] = useState<string | null>(null);
  const toolJob = jobs.find((j) => j.id === toolJobId);
  const toolBusy = toolJob?.state === "queued" || toolJob?.state === "running";
  const runTool = () => {
    const input = document.createElement("input");
    input.type = "file"; input.accept = ".png,.jpg,.jpeg,.webp,.mp4,.mov,.mkv,.webm";
    input.onchange = async () => {
      const f = input.files?.[0];
      if (!f) return;
      const job = await guard(() => uploadBytes<{ id: string }>(`/tools/upscale?name=${encodeURIComponent(f.name)}&scale=${toolScale}`, f));
      if (job) setToolJobId(job.id);
    };
    input.click();
  };
  const [kits, setKits] = useState<Kit[]>([]);
  const [kit, setKit] = useState<Kit>(emptyKit);
  const [loras, setLoras] = useState<Lora[]>([]);
  const [lora, setLora] = useState<Lora>(emptyLora);
  const [stamp, setStamp] = useState(0);
  const systemFonts = useSystemFonts();
  const lists = useLists();
  const [voices, setVoices] = useState<Voice[]>([]);
  const addVoice = () => {
    const input = document.createElement("input");
    input.type = "file"; input.accept = ".wav";
    input.onchange = async () => {
      const f = input.files?.[0];
      if (!f) return;
      const q = new URLSearchParams({ name: f.name.replace(/\.[^.]+$/, ""), file: f.name });
      if (await guard(() => uploadBytes(`/voices?${q.toString()}`, f))) refresh();
    };
    input.click();
  };
  const token = sessionStorage.getItem("addmixer-token") ?? "";
  const families = Array.from(new Set((modules?.modules ?? []).map((m) => (m.capabilities as any)?.lora_family).filter(Boolean))) as string[];

  const refresh = () => {
    void guard(() => api<Kit[]>("GET", "/brand-kits")).then((k) => k && setKits(k));
    void guard(() => api<Lora[]>("GET", "/loras")).then((l) => l && setLoras(l));
    void guard(() => api<Voice[]>("GET", "/voices")).then((v) => v && setVoices(v));
    useStore.setState({ lists: null }); // the brief's list of brand kits is read again
  };
  useEffect(refresh, []); // eslint-disable-line react-hooks/exhaustive-deps

  const saveKit = async (logo?: File) => {
    const saved = await guard(() => api<Kit>("POST", "/brand-kits", kit));
    if (!saved) return;
    if (logo) await guard(() => uploadBytes(`/brand-kits/${saved.id}/logo?name=${encodeURIComponent(logo.name)}`, logo));
    setKit(emptyKit); setStamp(Date.now()); refresh();
  };
  const pickLogo = () => {
    const input = document.createElement("input");
    input.type = "file"; input.accept = ".png,.webp,.svg,.jpg,.jpeg";
    input.onchange = () => { if (input.files?.[0]) void saveKit(input.files[0]); };
    input.click();
  };

  return (
    <main className="models">
      <div className="column">
        <section className="box">
          <h2>{t("library.brandKits")}</h2>
          <p className="muted small">{t("library.brandHint")}</p>
          <div className="module-list">
            {kits.map((k) => (
              <div key={k.id} className="module wide">
                <div className="row">
                  {k.logo && <img className="kit-logo" src={`/api/brand-kits/${k.id}/logo?token=${token}&v=${stamp}`} alt="" />}
                  <span className="title grow">{k.name}</span>
                  {k.colors.map((c, i) => <span key={i} className="swatch" style={{ background: c }} title={c} />)}
                </div>
                <div className="muted small">{[k.fonts.join(", "), text(lists?.tones?.find((o) => o.id === k.tone)?.name, k.tone)].filter(Boolean).join(" · ")}</div>
                <div className="row">
                  <button onClick={() => setKit(k)}>{t("library.edit")}</button>
                  <button onClick={() => void guard(() => api("DELETE", `/brand-kits/${k.id}`)).then(refresh)}>{t("sources.remove")}</button>
                </div>
              </div>
            ))}
          </div>
          <form onSubmit={(e) => { e.preventDefault(); void saveKit(); }}>
            <h3>{kit.id ? t("library.editKit") : t("library.newKit")}</h3>
            <label>{t("models.endpointName")}<input value={kit.name} onChange={(e) => setKit({ ...kit, name: e.target.value })} /></label>
            <label>{t("library.colors")}
              <div className="row wrap">
                {kit.colors.map((c, i) => <input key={i} type="color" value={c} onChange={(e) => setKit({ ...kit, colors: kit.colors.map((x, j) => (j === i ? e.target.value : x)) })} />)}
                <button type="button" onClick={() => setKit({ ...kit, colors: [...kit.colors, "#ffffff"] })}>+</button>
                {kit.colors.length > 0 && <button type="button" onClick={() => setKit({ ...kit, colors: kit.colors.slice(0, -1) })}>−</button>}
              </div>
            </label>
            <label>{t("library.fonts")}
              <div className="row wrap">
                {kit.fonts.map((f) => (
                  <span key={f} className="chip on" style={{ fontFamily: `"${f}"` }}>{f}
                    <button type="button" className="link" onClick={() => setKit({ ...kit, fonts: kit.fonts.filter((x) => x !== f) })}>×</button>
                  </span>
                ))}
                <select value="" onChange={(e) => { if (e.target.value && !kit.fonts.includes(e.target.value)) setKit({ ...kit, fonts: [...kit.fonts, e.target.value] }); }}>
                  <option value="">{t("library.addFont")}</option>
                  {systemFonts.filter((f) => !kit.fonts.includes(f)).map((f) => <option key={f} value={f} style={{ fontFamily: `"${f}"` }}>{f}</option>)}
                </select>
              </div>
            </label>
            <label>{t("library.tone")}
              <select value={kit.tone} onChange={(e) => setKit({ ...kit, tone: e.target.value })}>
                <option value="">—</option>
                {(lists?.tones ?? []).map((o) => <option key={o.id} value={o.id}>{text(o.name, o.id)}</option>)}
              </select>
            </label>
            <div className="row wrap">
              <button type="submit" className="primary" disabled={!kit.name.trim()}>{t("card.save")}</button>
              <button type="button" disabled={!kit.name.trim()} onClick={pickLogo}>{t("library.saveWithLogo")}</button>
              {kit.id && <button type="button" onClick={() => setKit(emptyKit)}>{t("card.discard")}</button>}
            </div>
          </form>
        </section>
      </div>
      <div className="column">
        <section className="box">
          <h2>{t("library.voices")}</h2>
          <p className="muted small">{t("library.voiceHint")}</p>
          <div className="module-list">
            {voices.map((v) => (
              <div key={v.id} className="module wide">
                <div className="row"><span className="title grow">{v.name}</span></div>
                <audio controls src={`/api/voices/${v.id}/sample?token=${token}`} />
                <div className="row"><button onClick={() => void guard(() => api("DELETE", `/voices/${v.id}`)).then(refresh)}>{t("sources.remove")}</button></div>
              </div>
            ))}
          </div>
          <div className="row"><button className="primary" onClick={addVoice}>{t("library.chooseSample")}</button></div>
        </section>
        <section className="box">
          <h2>{t("library.upscaleTool")}</h2>
          <p className="muted small">{t("library.upscaleHint")}</p>
          <div className="row wrap">
            <label className="inline">{t("export.upscale")}
              <select value={toolScale} onChange={(e) => setToolScale(Number(e.target.value))}><option value={1.5}>×1.5</option><option value={2}>×2</option><option value={4}>×4</option></select>
            </label>
            <button className="primary" disabled={toolBusy} onClick={runTool}>{t("library.upscaleChoose")}</button>
          </div>
          {toolJob && (toolJob.state === "queued" || toolJob.state === "running") && <><div className="progress"><span style={{ width: `${Math.round(toolJob.progress * 100)}%` }} /></div><div className="muted small">{toolJob.message}</div></>}
          {toolJob?.state === "failed" && toolJob.error && <div className="note error"><strong>{errorText(toolJob.error)}</strong>{toolJob.error.detail && <pre className="detail">{toolJob.error.detail}</pre>}</div>}
          {toolJob?.state === "done" && (toolJob as any).result?.file && (
            <p className="note ok-note">{t("library.upscaleDone")} <a href={`/api/tools/upscale/${encodeURIComponent((toolJob as any).result.file)}?token=${token}`} download>{(toolJob as any).result.file}</a>
              <span className="muted small"> · {(toolJob as any).result.path}</span></p>
          )}
        </section>
        <section className="box">
          <h2>{t("library.loras")}</h2>
          <p className="muted small">{t("library.loraHint")}</p>
          <div className="module-list">
            {loras.map((l) => (
              <div key={l.id} className="module wide">
                <div className="row"><span className="title grow">{l.name}</span><span className="badge">{l.family}</span></div>
                <div className={`small ${l.exists ? "muted" : "bad"}`}>{l.path}{!l.exists && ` — ${t("library.fileMissing")}`}</div>
                <div className="muted small">{t("library.strength")}: {l.strength}{l.trigger_words ? ` · ${l.trigger_words}` : ""}</div>
                <div className="row">
                  <button onClick={() => setLora(l)}>{t("library.edit")}</button>
                  <button onClick={() => void guard(() => api("DELETE", `/loras/${l.id}`)).then(refresh)}>{t("sources.remove")}</button>
                </div>
              </div>
            ))}
          </div>
          <form onSubmit={(e) => { e.preventDefault(); void guard(() => api("POST", "/loras", lora)).then((r) => { if (r) { setLora(emptyLora); refresh(); } }); }}>
            <h3>{lora.id ? t("library.editLora") : t("library.newLora")}</h3>
            <label>{t("library.loraFile")}<input value={lora.path} placeholder="/…/style.safetensors" onChange={(e) => setLora({ ...lora, path: e.target.value })} /></label>
            <label>{t("models.endpointName")}<input value={lora.name} onChange={(e) => setLora({ ...lora, name: e.target.value })} /></label>
            <label>{t("library.family")}
              <input list="lora-families" value={lora.family} onChange={(e) => setLora({ ...lora, family: e.target.value })} />
              <datalist id="lora-families">{families.map((f) => <option key={f} value={f} />)}</datalist>
            </label>
            <label>{t("library.trigger")}<input value={lora.trigger_words} onChange={(e) => setLora({ ...lora, trigger_words: e.target.value })} /></label>
            <label>{t("library.strength")}<input inputMode="decimal" value={lora.strength} onChange={(e) => setLora({ ...lora, strength: Number(e.target.value) || 0 })} /></label>
            <div className="row wrap">
              <button type="submit" className="primary" disabled={!lora.path.trim() || !lora.family.trim()}>{t("card.save")}</button>
              {lora.id && <button type="button" onClick={() => setLora(emptyLora)}>{t("card.discard")}</button>}
            </div>
          </form>
        </section>
      </div>
    </main>
  );
}
