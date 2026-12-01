// Editors of the text cards: sources, form fields with lists, product card, script, prompt.
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { api, fileUrl, uploadBytes, uploadSource } from "./api";
import { text, useStore } from "./store";
import type { Card, Lists, SourceEntry } from "./types";

type Field = Card["fields"][number];

export function useLists(): Lists | null {
  const { lists, guard } = useStore();
  useEffect(() => {
    if (!lists) void guard(() => api<Lists>("GET", "/lists")).then((l) => l && useStore.setState({ lists: l }));
  }, [lists, guard]);
  return lists;
}

function optionLabel(o: Record<string, any>, list?: string): string {
  if (list === "languages") {   // the language's own name, e.g. "polski (pl)"
    try { return `${new Intl.DisplayNames([o.id], { type: "language" }).of(o.id)} (${o.id})`; } catch { return o.id; }
  }
  if (typeof o.name === "string") return o.name;
  if (o.name) return text(o.name, o.id);
  return o.ratio ? `${o.id.replace("x", "×")} (${o.ratio})` : o.id.replace("x", "×");
}

/** "+" next to the brand kit and voice lists of the brief: adds an entry to the library without leaving the form.
 *  A voice is only a WAV sample to clone: "+" opens the file picker and nothing else. */
function AddToLibrary({ kind, onAdded }: { kind: "brand_kits" | "voices"; onAdded: (id: string) => void }) {
  const { t } = useTranslation();
  const { guard, project } = useStore();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [file, setFile] = useState<File | null>(null);
  // The brand's colours start as the theme's own (accent, background): the theme stays as it is until one is changed.
  const theme = project?.settings.theme?.colors;
  const fromTheme = theme ? [theme.accent, theme.bg] : [];
  const [colors, setColors] = useState<string[] | null>(null);
  const shown = colors ?? fromTheme;
  const changed = shown.some((c, i) => c !== fromTheme[i]);
  const picker = useRef<HTMLInputElement>(null);
  const voice = kind === "voices";
  const done = (id: string) => { useStore.setState({ lists: null }); onAdded(id); setOpen(false); setName(""); setFile(null); setColors(null); };
  const addVoice = async (f: File) => {
    const q = new URLSearchParams({ name: f.name.replace(/\.[^.]+$/, ""), file: f.name });
    const saved = await guard(() => uploadBytes<{ id: string }>(`/voices?${q.toString()}`, f));
    if (saved) done(saved.id);
  };
  const addKit = async () => {
    const saved = await guard(async () => {
      const kit = await api<{ id: string }>("POST", "/brand-kits", { name: name.trim(), colors: changed ? shown : [], fonts: [], tone: "" });
      if (file) await uploadBytes(`/brand-kits/${kit.id}/logo?name=${encodeURIComponent(file.name)}`, file);
      return kit;
    });
    if (saved) done(saved.id);
  };
  if (voice) {
    return (
      <>
        <button type="button" title={t("library.chooseSample")} onClick={() => picker.current?.click()}>+</button>
        <input ref={picker} type="file" hidden accept=".wav" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void addVoice(f); }} />
      </>
    );
  }
  if (!open) return <button type="button" title={t("library.newKit")} onClick={() => setOpen(true)}>+</button>;
  return (
    <div className="row wrap add-inline">
      <input placeholder={t("models.endpointName")} value={name} onChange={(e) => setName(e.target.value)} />
      <button type="button" onClick={() => picker.current?.click()}>{file ? file.name : t("library.chooseLogo")}</button>
      <input ref={picker} type="file" hidden accept=".png,.webp,.svg,.jpg,.jpeg" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
      {shown.map((c, i) => (
        <label key={i} className="row">{t(i === 0 ? "themes.color.accent" : "themes.color.bg")}
          <input type="color" value={c} onChange={(e) => setColors(shown.map((x, j) => (j === i ? e.target.value : x)))} />
        </label>
      ))}
      <button type="button" className="primary" disabled={!name.trim()} onClick={() => void addKit()}>{t("models.add")}</button>
      <button type="button" onClick={() => { setOpen(false); setColors(null); }}>{t("card.cancel")}</button>
      <span className={changed ? "note small" : "muted small"}>{t(changed ? "library.themeColorChanged" : "library.kitInline")}</span>
    </div>
  );
}

export function FieldInput({ field, value, onChange }: { field: Field; value: unknown; onChange: (v: unknown) => void }) {
  const lists = useLists();
  const options = ((field.options_from && lists?.[field.options_from as keyof Lists]) || []) as Record<string, any>[];
  if (field.type === "select") {
    const select = (
      <select value={String(value ?? "")} onChange={(e) => onChange(e.target.value)}>
        <option value="" disabled={field.required}>—</option>
        {options.map((o) => <option key={o.id} value={o.id}>{optionLabel(o, field.options_from ?? undefined)}</option>)}
      </select>
    );
    if (field.options_from === "brand_kits" || field.options_from === "voices") {
      return <div className="row wrap">{select}<AddToLibrary kind={field.options_from} onAdded={onChange} /></div>;
    }
    return select;
  }
  if (field.type === "multiselect") {
    const chosen = Array.isArray(value) ? (value as string[]) : [];
    return (
      <div className="chips">
        {options.map((o) => (
          <label key={o.id} className={`chip ${chosen.includes(o.id) ? "on" : ""}`}>
            <input type="checkbox" checked={chosen.includes(o.id)}
              onChange={() => onChange(chosen.includes(o.id) ? chosen.filter((x) => x !== o.id) : [...chosen, o.id])} />
            {optionLabel(o)}
          </label>
        ))}
      </div>
    );
  }
  if (field.type === "textarea") return <textarea rows={5} value={String(value ?? "")} onChange={(e) => onChange(e.target.value)} />;
  return <input value={String(value ?? "")} onChange={(e) => onChange(e.target.value)} />;
}

export interface SourcesData { text: string; entries: SourceEntry[] }

export function SourcesEditor({ pid, value, onChange }: { pid: string; value: SourcesData; onChange: (v: SourcesData) => void }) {
  const { t } = useTranslation();
  const { guard } = useStore();
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(0);
  const [over, setOver] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const latest = useRef(value);
  latest.current = value;

  const addFiles = async (files: FileList | File[]) => {
    for (const file of Array.from(files)) {
      setBusy((n) => n + 1);
      const entry = await guard(() => uploadSource(pid, file));
      setBusy((n) => n - 1);
      if (entry) onChange({ ...latest.current, entries: [...latest.current.entries, entry] });
    }
  };
  const addUrl = () => {
    const clean = url.trim();
    if (!clean) return;
    const id = Math.random().toString(16).slice(2, 10);
    onChange({ ...value, entries: [...value.entries, { id, kind: "url", name: clean, url: clean }] });
    setUrl("");
  };
  const remove = (id: string) => onChange({ ...value, entries: value.entries.filter((e) => e.id !== id) });
  const [framing, setFraming] = useState<SourceEntry | null>(null);
  const frame = async (e: SourceEntry, crop: Rect | null) => {
    setFraming(null);
    const original = e.original ?? e.path!;
    const { original: _o, crop: _c, ...rest } = e;
    const made = crop && await guard(() => api<{ path: string }>("POST", `/projects/${pid}/sources/crop`, { path: original, ...crop }));
    if (crop && !made) return;
    const next: SourceEntry = made ? { ...rest, path: made.path, original, crop: crop! } : { ...rest, path: original };
    onChange({ ...latest.current, entries: latest.current.entries.map((x) => (x.id === e.id ? next : x)) });
  };

  return (
    <div className="sources">
      <label>{t("sources.text")}
        <textarea rows={5} value={value.text} placeholder={t("sources.textHint")} onChange={(e) => onChange({ ...value, text: e.target.value })} />
      </label>
      <label>{t("sources.url")}
        <div className="row">
          <input className="grow" value={url} placeholder="https://…" onChange={(e) => setUrl(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addUrl(); } }} />
          <button type="button" disabled={!url.trim()} onClick={addUrl}>{t("sources.addUrl")}</button>
        </div>
      </label>
      <div className={`drop ${over ? "over" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); void addFiles(e.dataTransfer.files); }}>
        <span>{t("sources.drop")}</span>
        <button type="button" onClick={() => picker.current?.click()}>{t("sources.choose")}</button>
        <input ref={picker} type="file" multiple hidden
          accept=".png,.jpg,.jpeg,.webp,.bmp,.gif,.mp4,.mov,.mkv,.webm,.avi,.m4v,.mp3,.wav,.m4a,.flac,.ogg,.opus,.aac,.pdf,.docx,.srt,.txt,.md"
          onChange={(e) => { if (e.target.files) void addFiles(e.target.files); e.target.value = ""; }} />
        <div className="muted small">{t("sources.kinds")}</div>
        {busy > 0 && <div className="muted small">{t("sources.copying", { n: busy })}</div>}
      </div>
      {value.entries.length > 0 && (
        <ul className="source-list">
          {value.entries.map((e) => (
            <li key={e.id}>
              {e.kind === "image" && e.path ? <img src={fileUrl(pid, e.path)} alt="" /> : <span className="kind">{t(`sources.kind.${e.kind}`)}</span>}
              <span className="grow name" title={e.name}>{e.name}</span>
              {(e.kind === "video" || e.kind === "audio") && (
                <label className="check" title={t("sources.transcribeHint")}>
                  <input type="checkbox" checked={e.transcribe !== false}
                    onChange={(ev) => onChange({ ...value, entries: value.entries.map((x) => (x.id === e.id ? { ...x, transcribe: ev.target.checked } : x)) })} />
                  {t("sources.transcribe")}
                </label>
              )}
              {e.kind === "image" && (
                <label className="check" title={t("sources.cutoutHint")}>
                  <input type="checkbox" checked={Boolean(e.cutout)}
                    onChange={(ev) => onChange({ ...value, entries: value.entries.map((x) => (x.id === e.id ? { ...x, cutout: ev.target.checked } : x)) })} />
                  {t("sources.cutout")}
                </label>
              )}
              {e.kind === "image" && e.path && <button type="button" title={t("sources.frameHint")} onClick={() => setFraming(e)}>{t(e.crop ? "sources.framed" : "sources.frame")}</button>}
              <button type="button" onClick={() => remove(e.id)}>{t("sources.remove")}</button>
            </li>
          ))}
        </ul>
      )}
      {framing && <FrameDialog src={fileUrl(pid, framing.original ?? framing.path!)} start={framing.crop ?? null}
        onDone={(crop) => void frame(framing, crop)} onClose={() => setFraming(null)} />}
    </div>
  );
}

interface Rect { x: number; y: number; w: number; h: number }

/** The user drags a rectangle over the photo: the part of it that is used from now on. */
function FrameDialog({ src, start, onDone, onClose }: { src: string; start: Rect | null; onDone: (crop: Rect | null) => void; onClose: () => void }) {
  const { t } = useTranslation();
  const [rect, setRect] = useState<Rect | null>(start);
  const from = useRef<{ x: number; y: number } | null>(null);
  const at = (ev: React.PointerEvent<HTMLDivElement>) => {
    const b = ev.currentTarget.getBoundingClientRect();
    return { x: Math.min(1, Math.max(0, (ev.clientX - b.left) / b.width)), y: Math.min(1, Math.max(0, (ev.clientY - b.top) / b.height)) };
  };
  const pct = (n: number) => `${n * 100}%`;
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal" onClick={(ev) => ev.stopPropagation()}>
        <p>{t("sources.frameHint")}</p>
        <div className="frame-pick"
          onPointerDown={(ev) => { ev.currentTarget.setPointerCapture(ev.pointerId); from.current = at(ev); setRect(null); }}
          onPointerMove={(ev) => {
            if (!from.current) return;
            const a = from.current, b = at(ev);
            setRect({ x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), w: Math.abs(a.x - b.x), h: Math.abs(a.y - b.y) });
          }}
          onPointerUp={() => { from.current = null; }}>
          <img src={src} alt="" draggable={false} />
          {rect && <div className="frame-rect" style={{ left: pct(rect.x), top: pct(rect.y), width: pct(rect.w), height: pct(rect.h) }} />}
        </div>
        <div className="row">
          <button type="button" className="primary" disabled={!rect || rect.w < 0.02 || rect.h < 0.02} onClick={() => onDone(rect)}>{t("sources.frameUse")}</button>
          <button type="button" onClick={() => onDone(null)}>{t("sources.frameWhole")}</button>
          <button type="button" onClick={onClose}>{t("card.cancel")}</button>
        </div>
      </div>
    </div>
  );
}

const lines = (v: unknown) => (Array.isArray(v) ? v.join("\n") : "");
const rowsFor = (s: string) => Math.min(8, Math.max(1, Math.ceil(s.length / 70) + (s.match(/\n/g)?.length ?? 0)));

/** A result the user corrects before approving: product card fields, or the scenes of a script. */
export function DataEditor({ pid, data, onSave, onRegenerate, disabled }: {
  pid: string; data: Record<string, any>; onSave: (d: Record<string, any>) => void;
  onRegenerate?: (itemId: string) => void; disabled: boolean;
}) {
  const { t, i18n } = useTranslation();
  const lists = useLists();
  const [draft, setDraft] = useState(data);
  useEffect(() => setDraft(data), [data]);
  const dirty = JSON.stringify(draft) !== JSON.stringify(data);
  const label = (key: string) => (i18n.exists(`field.${key}`) ? t(`field.${key}`) : key.replace(/_/g, " "));
  const set = (key: string, v: unknown) => setDraft({ ...draft, [key]: v });

  return (
    <form className="data-editor" onSubmit={(e) => { e.preventDefault(); onSave(draft); }}>
      {Object.entries(draft).map(([key, v]) => {
        if (key === "category") {
          return (
            <label key={key}>{label(key)}
              <select value={v ?? ""} onChange={(e) => set(key, e.target.value)}>
                {(lists?.industries ?? []).map((o) => <option key={o.id} value={o.id}>{text(o.name, o.id)}</option>)}
              </select>
            </label>
          );
        }
        if (key === "photos") {
          if (!Array.isArray(v) || v.length === 0) return null;
          return (
            <div key={key} className="photos">
              <div className="label">{label(key)}</div>
              {v.map((p: any, i: number) => (
                <div key={p.file} className="photo">
                  <img src={fileUrl(pid, p.file)} alt="" />
                  <textarea rows={3} value={p.shows} onChange={(e) => set(key, v.map((x: any, j: number) => (j === i ? { ...x, shows: e.target.value } : x)))} />
                </div>
              ))}
            </div>
          );
        }
        if (key === "scenes" && Array.isArray(v)) {
          return (
            <div key={key} className="scenes">
              {v.map((scene: any, i: number) => (
                <fieldset key={scene.id ?? i}>
                  <legend>{t("field.scene", { n: i + 1 })}
                    {onRegenerate && <button type="button" disabled={disabled || dirty} title={dirty ? t("card.saveFirst") : ""} onClick={() => onRegenerate(String(scene.id))}>{t("card.regenerate")}</button>}
                  </legend>
                  {Object.entries(scene).filter(([k]) => !["id", "effect", "effect_why"].includes(k)).map(([k, sv]) => (
                    <label key={k}>{label(k)}
                      <textarea rows={rowsFor(String(sv))} value={String(sv ?? "")}
                        onChange={(e) => set(key, v.map((x: any, j: number) => (j === i ? { ...x, [k]: e.target.value } : x)))} />
                    </label>
                  ))}
                </fieldset>
              ))}
            </div>
          );
        }
        if (Array.isArray(v)) {
          return (
            <label key={key}>{label(key)} <span className="muted small">{t("field.onePerLine")}</span>
              <textarea rows={Math.max(3, v.length + 1)} value={lines(v)} onChange={(e) => set(key, e.target.value.split("\n"))}
                onBlur={() => set(key, (draft[key] as string[]).map((x) => x.trim()).filter(Boolean))} />
            </label>
          );
        }
        if (typeof v === "string") {
          return <label key={key}>{label(key)}<textarea rows={rowsFor(v)} value={v} onChange={(e) => set(key, e.target.value)} /></label>;
        }
        return null;
      })}
      <div className="actions">
        <button type="submit" className={dirty ? "primary" : ""} disabled={!dirty || disabled}>{t("card.saveCorrections")}</button>
        {dirty && <button type="button" onClick={() => setDraft(data)}>{t("card.discard")}</button>}
        {dirty && <span className="muted small">{t("card.unsaved")}</span>}
      </div>
    </form>
  );
}

/** The prompt put together from layers: visible and editable before generating (collapsed by default). */
export function PromptBox({ pid, card, value, onChange }: { pid: string; card: Card; value: string | null; onChange: (v: string | null) => void }) {
  const { t } = useTranslation();
  const [shown, setShown] = useState<{ layers: { id: string; title: string; text: string }[]; prompt: string } | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open || !card.runnable) return;
    let alive = true;
    void api<typeof shown>("GET", `/projects/${pid}/cards/${card.id}/prompt`).then((p) => alive && setShown(p)).catch(() => undefined);
    return () => { alive = false; };
  }, [open, pid, card.id, card.runnable, card.state]);
  return (
    <details className="prompt" onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary>{t("prompt.title")}{value !== null && <span className="tag">{t("prompt.edited")}</span>}</summary>
      {!card.runnable && <p className="muted small">{t("prompt.locked")}</p>}
      {shown && (
        <>
          <p className="muted small">{t("prompt.hint", { layers: shown.layers.map((l) => t(`prompt.layer.${l.id}`, l.title)).join(" + ") })}</p>
          <textarea rows={14} value={value ?? shown.prompt} onChange={(e) => onChange(e.target.value === shown.prompt ? null : e.target.value)} />
          {value !== null && <button type="button" onClick={() => onChange(null)}>{t("prompt.reset")}</button>}
        </>
      )}
    </details>
  );
}

interface SceneChoice { id: string; kind: string | null; mode: "own" | "reference" | "generate" | "none"; file: string | null; candidates: { file: string; shows: string }[]; why: string; scenery: string }
interface MaterialsData { scenes: SceneChoice[]; materials: { id: string; file: string; name?: string; shows: string; cutout?: boolean }[] }

/** Card "Scene materials": the model proposes the user's pictures for every scene, the user decides (SPEC 10). */
export function MaterialsEditor({ pid, data, onSave, disabled }: { pid: string; data: MaterialsData; onSave: (d: MaterialsData) => void; disabled: boolean }) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState(data);
  const [all, setAll] = useState<string | null>(null);   // scene whose full list of materials is open
  useEffect(() => setDraft(data), [data]);
  const dirty = JSON.stringify(draft) !== JSON.stringify(data);
  const set = (id: string, patch: Partial<SceneChoice>) => setDraft({ ...draft, scenes: draft.scenes.map((s) => (s.id === id ? { ...s, ...patch } : s)) });
  // A product without a background is never shown as it is: it can only be the reference for a new picture.
  const cutout = (file: string | null) => Boolean(draft.materials.find((m) => m.file === file)?.cutout);
  const pick = (s: SceneChoice, file: string) => set(s.id, { file, mode: cutout(file) ? "reference" : s.mode === "generate" ? "own" : s.mode });
  return (
    <div className="data-editor materials">
      {draft.materials.length === 0 && <p className="note">{t("materials.none")}</p>}
      {draft.scenes.map((s, i) => (
        <fieldset key={s.id}>
          <legend>{t("field.scene", { n: i + 1 })}{s.kind && <span className="muted small"> · {t(`materials.kind.${s.kind}`, s.kind)}</span>}</legend>
          {s.mode === "none" ? <p className="muted small">{t("materials.noPicture")}</p> : (
            <>
              <div className="row wrap">
                {(["own", "reference", "generate"] as const).map((m) => (
                  <label key={m} className={`chip ${s.mode === m ? "on" : ""}`}>
                    <input type="radio" checked={s.mode === m} disabled={(m !== "generate" && draft.materials.length === 0) || (m === "own" && cutout(s.file))}
                      onChange={() => set(s.id, { mode: m, file: m === "generate" ? null : s.file ?? s.candidates[0]?.file ?? draft.materials[0]?.file ?? null })} />
                    {t(`materials.mode.${m}`)}
                  </label>
                ))}
              </div>
              {s.why && <div className="muted small">{s.why}</div>}
              {s.mode !== "generate" && (
                <div className="thumbs">
                  {(all === s.id ? draft.materials.map((m) => ({ file: m.file, shows: m.shows })) : s.candidates).map((c) => (
                    <button type="button" key={c.file} className={`thumb ${s.file === c.file ? "selected" : ""}`} title={c.shows} onClick={() => pick(s, c.file)}>
                      <img src={fileUrl(pid, c.file)} alt="" />
                    </button>
                  ))}
                  {draft.materials.length > s.candidates.length && (
                    <button type="button" onClick={() => setAll(all === s.id ? null : s.id)}>{all === s.id ? t("materials.onlyProposed") : t("materials.showAll", { n: draft.materials.length })}</button>
                  )}
                </div>
              )}
              {s.mode === "reference" && (
                <label>{t("materials.scenery")}
                  <textarea rows={3} value={s.scenery ?? ""} onChange={(e) => set(s.id, { scenery: e.target.value })} />
                </label>
              )}
            </>
          )}
        </fieldset>
      ))}
      <div className="actions">
        <button className={dirty ? "primary" : ""} disabled={!dirty || disabled} onClick={() => onSave(draft)}>{t("card.saveCorrections")}</button>
        {dirty && <button type="button" onClick={() => setDraft(data)}>{t("card.discard")}</button>}
        {dirty && <span className="muted small">{t("card.unsaved")}</span>}
      </div>
    </div>
  );
}
