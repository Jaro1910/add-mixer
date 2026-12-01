import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api, fileUrl } from "./api";
import { DataEditor, FieldInput, MaterialsEditor, PromptBox, SourcesEditor, useLists } from "./Editors";
import type { SourcesData } from "./Editors";
import Editor from "./scene/Editor";
import ExportPanel from "./scene/ExportPanel";
import { badgeState } from "./ProjectScreen";
import { errorText, text, useStore } from "./store";
import type { Card, Item, ProjectView, Version } from "./types";

const SOUND = ["voiceover", "subtitles", "music"];

function when(iso: string, lang: string): string {
  return new Date(iso).toLocaleString(lang, { dateStyle: "short", timeStyle: "medium" });
}

function DataView({ data }: { data: unknown }) {
  if (data === null || data === undefined || (typeof data === "object" && Object.keys(data as object).length === 0)) return null;
  if (typeof data !== "object" || Array.isArray(data)) return <pre className="data">{JSON.stringify(data, null, 2)}</pre>;
  return (
    <dl className="data">
      {Object.entries(data as Record<string, unknown>).map(([k, v]) => (
        <div key={k}>
          <dt>{k.replace(/_/g, " ")}</dt>
          <dd>{typeof v === "object" && v !== null ? <pre>{JSON.stringify(v, null, 2)}</pre> : String(v)}</dd>
        </div>
      ))}
    </dl>
  );
}

function ItemView({ pid, item, single, canRegenerate, onRegenerate, advanced }: {
  pid: string; item: Item; single: boolean; canRegenerate: boolean; onRegenerate: () => void; advanced: boolean;
}) {
  const { t } = useTranslation();
  const m = item.meta ?? {};
  return (
    <article className="item">
      {!single && (
        <header>
          <strong>{t("card.element")} {item.id}</strong>
          {canRegenerate && <button onClick={onRegenerate}>{t("card.regenerate")}</button>}
        </header>
      )}
      <div className="media">
        {item.files.map((f) => {
          const url = fileUrl(pid, f.path);
          if (f.kind === "image") return <figure key={f.path}><img src={url} alt={f.name} /><figcaption>{f.name}</figcaption></figure>;
          if (f.kind === "audio") return <figure key={f.path}><audio controls src={url} /><figcaption>{f.name}</figcaption></figure>;
          if (f.kind === "video") return <figure key={f.path}><video controls src={url} /><figcaption>{f.name}</figcaption></figure>;
          return <a key={f.path} href={url} target="_blank" rel="noreferrer">{f.name}</a>;
        })}
      </div>
      <DataView data={item.data} />
      {m.module && (
        <details className="meta" open={false}>
          <summary>{t("card.metadata")}</summary>
          <dl className="data">
            <div><dt>{t("card.module")}</dt><dd>{m.module}</dd></div>
            <div><dt>{t("card.model")}</dt><dd>{m.model}</dd></div>
            <div><dt>{t("card.moduleVersion")}</dt><dd>{m.version}</dd></div>
            <div><dt>{t("card.seed")}</dt><dd>{String(m.seed)}</dd></div>
            {advanced && <div><dt>{t("card.params")}</dt><dd><pre>{JSON.stringify(m.params, null, 2)}</pre></dd></div>}
          </dl>
        </details>
      )}
    </article>
  );
}

/** LoRA for the image model: shown only when the active model reports that it takes LoRA, and only its family. */
function LoraChoice({ moduleId, value, onChange }: { moduleId: string | null; value: string[] | null; onChange: (v: string[]) => void }) {
  const { t } = useTranslation();
  const { modules } = useStore();
  const [all, setAll] = useState<{ id: string; name: string; family: string; exists: boolean }[]>([]);
  const caps = (modules?.modules.find((m) => m.id === moduleId)?.capabilities ?? {}) as { lora?: boolean; lora_family?: string };
  useEffect(() => { if (caps.lora) void api<typeof all>("GET", "/loras").then(setAll).catch(() => undefined); }, [caps.lora, moduleId]);
  const fitting = all.filter((l) => l.family === caps.lora_family && l.exists);
  if (!caps.lora || fitting.length === 0) return null;
  const chosen = value ?? [];
  return (
    <div className="row wrap">
      <span>LoRA:</span>
      {fitting.map((l) => (
        <label key={l.id} className={`chip ${chosen.includes(l.id) ? "on" : ""}`}>
          <input type="checkbox" checked={chosen.includes(l.id)} onChange={() => onChange(chosen.includes(l.id) ? chosen.filter((x) => x !== l.id) : [...chosen, l.id])} />{l.name}
        </label>
      ))}
      <span className="muted small">{t("images.loraHint")}</span>
    </div>
  );
}

/** One element of a sound card: the recording, its text (changeable, then recorded again) or its subtitle lines. */
function SoundItem({ pid, item, kind, canRegenerate, onRegenerate, onEdit }: {
  pid: string; item: Item; kind: string; canRegenerate: boolean; onRegenerate: (text: string) => void; onEdit: (data: unknown) => void;
}) {
  const { t } = useTranslation();
  const d = item.data as Record<string, any>;
  const [value, setValue] = useState(String(d.spoken ?? d.text ?? ""));
  const sizes = Object.keys(d.lines ?? {});
  const [size, setSize] = useState(sizes[0] ?? "");
  const [lines, setLines] = useState<string>("");
  useEffect(() => { setLines(((d.lines ?? {})[size] ?? []).map((l: any) => l.text).join("\n")); }, [size, item]); // eslint-disable-line react-hooks/exhaustive-deps
  const original = ((d.lines ?? {})[size] ?? []) as { start: number; end: number; text: string }[];
  const edited = lines.split("\n");
  return (
    <article className="item">
      <header><strong>{d.scene && d.scene !== "srt" ? t("field.scene", { n: d.scene }) : t(`sound.${kind}`)}</strong>
        {typeof d.duration === "number" && <span className="muted small">{d.duration.toFixed(1)} s</span>}</header>
      {item.files.map((f) => <audio key={f.path} controls src={fileUrl(pid, f.path)} />)}
      {kind === "voiceover" && (
        <>
          <div className="small">{d.text}</div>
          <label className="muted small">{t("sound.spoken")}</label>
          <textarea rows={3} value={value} onChange={(e) => setValue(e.target.value)} />
          <button disabled={!canRegenerate || !value.trim()} onClick={() => onRegenerate(value)}>{t("sound.recordAgain")}</button>
        </>
      )}
      {kind === "subtitles" && (
        <>
          <div className="tabs">{sizes.map((s) => <button key={s} className={s === size ? "selected" : ""} onClick={() => setSize(s)}>{s.replace("x", "×")}</button>)}</div>
          <textarea rows={Math.max(2, original.length)} value={lines} onChange={(e) => setLines(e.target.value)} />
          <div className="muted small">{original.map((l) => `${l.start.toFixed(2)}–${l.end.toFixed(2)}`).join(" · ")}</div>
          <button disabled={edited.length !== original.length || lines === original.map((l) => l.text).join("\n")}
            title={edited.length !== original.length ? t("sound.sameLines") : ""}
            onClick={() => onEdit({ ...d, lines: { ...d.lines, [size]: original.map((l, i) => ({ ...l, text: edited[i] })) } })}>{t("card.saveCorrections")}</button>
          {item.meta?.edited && <span className="tag">{t("sound.locked")}</span>}
        </>
      )}
      {kind === "music" && <div className="muted small">{d.description}</div>}
    </article>
  );
}

/** A ready SRT file from the sources is used for the subtitles without changes (SPEC 11). */
function SrtChoice({ pid, disabled, onUse }: { pid: string; disabled: boolean; onUse: (path: string) => void }) {
  const { t } = useTranslation();
  const { project } = useStore();
  const [files, setFiles] = useState<{ name: string; path: string }[]>([]);
  const sources = project?.cards.find((c) => c.id === "sources");
  useEffect(() => {
    if (!sources || sources.usable === null) return;
    void api<Version>("GET", `/projects/${pid}/cards/sources/versions/${sources.usable}`)
      .then((v) => setFiles((((v.items[0]?.data as any)?.entries ?? []) as any[]).filter((e) => e.kind === "srt")))
      .catch(() => undefined);
  }, [pid, sources?.usable]); // eslint-disable-line react-hooks/exhaustive-deps
  if (files.length === 0) return null;
  return (
    <div className="row wrap">
      <span>{t("sound.srtReady")}</span>
      {files.map((f) => <button key={f.path} disabled={disabled} onClick={() => onUse(f.path)}>{f.name}</button>)}
    </div>
  );
}

function SceneImage({ pid, item, canRegenerate, onRegenerate, onChoose }: {
  pid: string; item: Item; canRegenerate: boolean; onRegenerate: (prompt: string) => void; onChoose: (path: string) => void;
}) {
  const { t } = useTranslation();
  const d = item.data as { scene: string; size: string; prompt: string; mode?: string; chosen?: string };
  const [prompt, setPrompt] = useState(d.prompt);
  const chosen = d.chosen ?? item.files[0]?.path;
  const own = d.mode === "own";
  return (
    <article className="item">
      <header><strong>{t("field.scene", { n: d.scene })} · {d.size.replace("x", "×")}</strong>
        {d.mode && <span className="muted small">{t(`materials.mode.${d.mode}`)}</span>}</header>
      <div className="media">{chosen && <figure><img src={fileUrl(pid, chosen)} alt="" /></figure>}</div>
      {item.files.length > 1 && (
        <div className="thumbs">
          {item.files.map((f) => (
            <button type="button" key={f.path} className={`thumb ${f.path === chosen ? "selected" : ""}`} disabled={!canRegenerate} title={t("images.choose")} onClick={() => onChoose(f.path)}>
              <img src={fileUrl(pid, f.path)} alt="" />
            </button>
          ))}
        </div>
      )}
      {!own && <label>{t("images.prompt")}<textarea rows={4} value={prompt} onChange={(e) => setPrompt(e.target.value)} /></label>}
      {item.meta?.fitted && <div className="muted small">{t("images.fitted", { from: item.meta.generated ?? item.meta.original })}</div>}
      {!own && <button disabled={!canRegenerate} onClick={() => onRegenerate(prompt)}>{t("images.another")}</button>}
    </article>
  );
}

/** The voice of the voice-over: which one it is, and keeping it in the library to use it in other ads. */
function KeepVoice({ pid, cardId, voice }: { pid: string; cardId: string; voice?: string }) {
  const { t } = useTranslation();
  const { guard } = useStore();
  const [name, setName] = useState<string | null>(null);
  const [kept, setKept] = useState(false);
  return (
    <div className="row wrap">
      {voice && <span className="muted small grow">{t("sound.voice")}: {voice}</span>}
      {name === null ? <button disabled={kept} onClick={() => setName("")}>{kept ? t("sound.voiceKept") : t("sound.keepVoice")}</button> : (
        <>
          <input placeholder={t("models.endpointName")} value={name} onChange={(e) => setName(e.target.value)} autoFocus />
          <button className="primary" disabled={!name.trim()} onClick={() => void guard(() => api("POST", `/projects/${pid}/cards/${cardId}/keep-voice?name=${encodeURIComponent(name)}`)).then((v) => { if (v) { setKept(true); setName(null); } })}>{t("card.save")}</button>
        </>
      )}
    </div>
  );
}

export default function CardPanel({ card }: { card: Card }) {
  const { t, i18n } = useTranslation();
  const { project, settings, guard, modules } = useStore();
  const advanced = settings.ui_mode === "advanced";
  const pid = project!.id;
  const [version, setVersion] = useState<Version | null>(null);
  const [form, setForm] = useState<Record<string, unknown>>({});
  const [prompt, setPrompt] = useState<string | null>(null);
  const [loras, setLoras] = useState<string[] | null>(null);
  const lists = useLists();
  const isSources = card.fields.some((f) => f.type === "sources");
  const [seed, setSeed] = useState("");
  const title = (id: string) => text(project!.cards.find((c) => c.id === id)?.title, id);

  useEffect(() => {
    let alive = true;
    if (card.current === null) {
      setVersion(null);
      if (card.kind === "input" && isSources) setForm({ text: "", entries: [] });
      else if (card.kind === "input") {
        void api<Record<string, unknown>>("GET", `/projects/${pid}/cards/${card.id}/defaults`).then((d) => {
          if (!alive) return;
          if (card.fields.some((f) => f.id === "language") && !d.language) d.language = i18n.language.slice(0, 2);
          setForm(d);
        }).catch(() => alive && setForm({}));
      }
      return () => { alive = false; };
    }
    void guard(() => api<Version>("GET", `/projects/${pid}/cards/${card.id}/versions/${card.current}`)).then((v) => {
      if (!alive || !v) return;
      setVersion(v);
      if (card.kind === "input") setForm({ ...((v.items[0]?.data ?? {}) as Record<string, unknown>) });
    });
    return () => { alive = false; };
    // card.state changes when earlier cards change, which changes `fresh`
  }, [pid, card.id, card.current, card.state, card.kind, card.fields, guard, isSources, i18n.language]);
  useEffect(() => setPrompt(null), [card.id]);

  const act = async (path: string, body?: unknown) => {
    const view = await guard(() => api<ProjectView>("POST", `/projects/${pid}/cards/${card.id}/${path}`, body ?? {}));
    if (view && "cards" in view) useStore.setState({ project: view });
    else void useStore.getState().refreshProject();
  };
  const run = (itemId?: string) => {
    const params: Record<string, unknown> = {};
    if (seed.trim() !== "" && !Number.isNaN(Number(seed))) params.seed = Number(seed);
    if (prompt !== null && !itemId) params.prompt = prompt;
    if (card.task === "scene_images" && loras !== null) params.loras = loras.map((id) => ({ id }));
    return act("run", { params, item_id: itemId ?? null });
  };

  const empty = (v: unknown) => v === undefined || v === null || v === "" || (Array.isArray(v) && v.length === 0);
  const formComplete = isSources
    ? !empty(String(form.text ?? "").trim()) || !empty(form.entries)
    : card.fields.every((f) => !f.required || !empty(form[f.id]));
  void lists;
  const s = badgeState(card);
  const job = card.job;
  const busy = Boolean(job);
  const moduleName = modules?.modules.find((m) => m.id === card.module)?.name ?? card.module;

  return (
    <main className="panel">
      <header className="panel-head">
        <h1>{text(card.title, card.id)}</h1>
        <span className={`badge ${s}`}>{t(`state.${s}`)}</span>
        {advanced && card.role && <span className="muted small">{t(`role.${card.role}`)} · {moduleName ?? "—"}</span>}
      </header>

      {card.state === "locked" && <p className="note">{t("card.lockedBy", { cards: card.blocked_by.map(title).join(", ") })}</p>}
      {card.state === "stale" && (
        <p className="note warn">
          {card.runnable ? t("card.stale") : t("card.staleBlocked", { cards: card.blocked_by.map(title).join(", ") })}
        </p>
      )}
      {card.state === "review" && card.usable !== null && <p className="note">{t("card.reviewOverApproved", { n: card.usable })}</p>}
      {card.needs_module && card.module === null && <p className="note warn">{t("card.noModule", { role: t(`role.${card.role}`) })}</p>}
      {card.last_error && !busy && (
        <div className="note error" role="alert">
          <strong>{t("card.lastError")}{card.last_error.at ? ` (${when(card.last_error.at, i18n.language)})` : ""}</strong>
          <div>{errorText(card.last_error)}</div>
          {card.last_error.detail && <pre className="detail">{card.last_error.detail}</pre>}
        </div>
      )}

      {card.kind === "editor" && card.runnable && <Editor pid={pid} cardId={card.id} busy={busy} onSnapshot={() => void act("snapshot")} />}
      {card.kind === "export" && card.runnable && (
        <ExportPanel pid={pid} cardId={card.id} disabled={busy} video={(card as any).params?.output === "video"} quality={(card as any).params?.quality}
          editorCard={card.requires.find((r) => project!.cards.find((c) => c.id === r)?.kind === "editor") ?? "editor"}
          editorVersion={project!.cards.find((c) => c.kind === "editor" && card.requires.includes(c.id))?.usable ?? null} />
      )}
      {card.kind === "editor" || card.kind === "export" ? null : card.kind === "input" ? (
        <form className="input-form" onSubmit={(e) => { e.preventDefault(); void act("submit", { data: form }); }}>
          {isSources
            ? <SourcesEditor pid={pid} value={{ text: String(form.text ?? ""), entries: (form.entries ?? []) as SourcesData["entries"] }} onChange={(v) => setForm({ ...v })} />
            : card.fields.map((f) => (
              <label key={f.id}>{text(f.label, f.id)}
                <FieldInput field={f} value={form[f.id]} onChange={(v) => setForm((cur) => ({ ...cur, [f.id]: v }))} />
              </label>
            ))}
          <div className="actions">
            <button type="submit" className={card.current === null ? "primary" : ""} disabled={!card.runnable || !formComplete}>
              {card.current === null ? t("card.save") : t("card.saveNew")}
            </button>
          </div>
        </form>
      ) : (
        <>
        {card.kind === "task" && ["product", "script", "music"].includes(card.task ?? "") && <PromptBox pid={pid} card={card} value={prompt} onChange={setPrompt} />}
        {card.kind === "task" && card.task === "scene_images" && card.current === null && <p className="muted small">{t("images.hint")}</p>}
        {card.kind === "task" && card.task === "subtitles" && <SrtChoice pid={pid} disabled={!card.runnable || busy} onUse={(path) => void act("run", { params: { srt: path }, item_id: null })} />}
        {card.kind === "task" && card.task === "scene_images" && <LoraChoice moduleId={card.module} value={loras} onChange={setLoras} />}
        <div className="actions">
          <button className={card.current === null || card.state === "stale" ? "primary" : ""} disabled={!card.runnable || busy || (card.needs_module && card.module === null)} onClick={() => void run()}>
            {card.current === null ? t("card.run") : t("card.rerun")}
          </button>
          {advanced && (
            <>
              <label className="inline">{t("card.seedInput")}<input className="short" inputMode="numeric" value={seed} onChange={(e) => setSeed(e.target.value)} /></label>
            </>
          )}
        </div>
        </>
      )}

      {job && (
        <div className="progress-box">
          <div className="progress"><span style={{ width: `${Math.round(job.progress * 100)}%` }} /></div>
          <span className="muted small">
            {job.state === "queued" ? t("card.waitingGpu") : `${Math.round(job.progress * 100)}%${job.device ? ` · ${job.device}` : ""}${job.message ? ` · ${job.message}` : ""}`}
          </span>
          <button disabled={job.cancel_requested} onClick={() => void guard(() => api("POST", `/jobs/${job.id}/cancel`))}>{t("card.cancel")}</button>
        </div>
      )}

      <section className="result">
        {card.current === null && <p className="muted">{t("card.noResult")}</p>}
        {version && card.current !== null && (
          <>
            <div className="approve-bar">
              <div>
                <strong>{t("card.version", { n: version.n })}</strong>
                <span className="muted small"> · {when(version.created, i18n.language)} · {t(`card.origin.${version.origin}`, { item: version.regenerated_item ?? "" })}</span>
                {Object.keys(version.inputs).length > 0 && (
                  <div className="muted small">
                    {t("card.madeFrom")}: {Object.entries(version.inputs).map(([c, n]) => `${title(c)} v${n}`).join(", ")}
                    {!version.fresh && <span className="bad"> — {t("card.notFresh")}</span>}
                  </div>
                )}
              </div>
              <div className="actions">
                {card.can_approve && <button className="primary" disabled={busy} title={t("card.approveHint")} onClick={() => void act("approve")}>{t("card.approve")}</button>}
                {card.state === "approved" && <button disabled={busy} onClick={() => void act("unapprove")}>{t("card.unapprove")}</button>}
              </div>
            </div>
            {card.kind === "export" && (
              <div className="items">
                {version.items.map((it) => {
                  const d = it.data as any;
                  const movie = it.files.find((f) => f.kind === "video");
                  return (
                    <article key={it.id} className="item">
                      <header><strong>{d.page ? `${t("field.scene", { n: d.page })} · ` : ""}{String(d.size).replace("x", "×")}</strong>
                        {d.duration && <span className="muted small">{Number(d.duration).toFixed(1)} s · {d.fps} fps{d.quality === "preview" ? ` · ${t("export.previewQuality")}` : ""}</span>}</header>
                      <div className="media">{movie ? <figure><video controls src={fileUrl(pid, movie.path)} /></figure> : <figure><img src={fileUrl(pid, it.files[0].path)} alt="" /></figure>}</div>
                      <div className="row wrap">{it.files.map((f) => <a key={f.path} href={fileUrl(pid, f.path)} download={f.name}>{f.name.split(".").pop()!.toUpperCase()}</a>)}</div>
                    </article>
                  );
                })}
                <p className="muted small">{t("export.where", { path: `${project!.path}/cards/${card.id}/files` })} {window.addmixer?.showFile && <button onClick={() => void window.addmixer!.showFile!(`${project!.path}/${version.items[0].files[0].path}`)}>{t("export.show")}</button>}</p>
              </div>
            )}
            {card.kind === "task" && card.task === "scene_images" && (
              <div className="items">
                {version.items.map((it) => (
                  <SceneImage key={it.id + (it.files[0]?.path ?? "") + String((it.data as any)?.chosen)} pid={pid} item={it} canRegenerate={version.fresh && !busy && card.runnable}
                    onChoose={(path) => void act("edit", { data: { ...(it.data as object), chosen: path }, item_id: it.id })}
                    onRegenerate={(prompt) => void act("run", { params: { prompts: { [it.id]: prompt } }, item_id: it.id })} />
                ))}
              </div>
            )}
            {card.kind === "task" && card.task === "voiceover" && version.items[0] && <KeepVoice pid={pid} cardId={card.id} voice={version.items[0].meta?.voice as string | undefined} />}
            {card.kind === "task" && SOUND.includes(card.task ?? "") && (
              <div className="items">
                {version.items.map((it) => (
                  <SoundItem key={it.id + (it.files[0]?.path ?? "") + version.n} pid={pid} item={it} kind={card.task!} canRegenerate={version.fresh && !busy && card.runnable}
                    onRegenerate={(txt) => void act("run", { params: { texts: { [it.id]: txt } }, item_id: it.id })}
                    onEdit={(data) => void act("edit", { data, item_id: it.id })} />
                ))}
              </div>
            )}
            {card.kind === "task" && card.task === "materials" && version.items[0] && (
              version.fresh
                ? <MaterialsEditor pid={pid} data={version.items[0].data as any} disabled={busy} onSave={(d) => void act("edit", { data: d })} />
                : <DataView data={version.items[0].data} />
            )}
            {card.kind === "task" && card.task === "scene_videos" && (
              <div className="items">
                {version.items.map((it) => (
                  <ItemView key={it.id + (it.files[0]?.path ?? "")} pid={pid} item={it} single={false} advanced={advanced}
                    canRegenerate={version.fresh && !busy && card.runnable} onRegenerate={() => void run(it.id)} />
                ))}
              </div>
            )}
            {card.kind === "task" && !["scene_images", "materials", "scene_videos"].includes(card.task ?? "") && !SOUND.includes(card.task ?? "") && version.items[0] && (
              <>
                {(version.items[0].meta?.warnings ?? []).length > 0 && (
                  <div className="note warn">
                    <strong>{t("card.sourcesSkipped")}</strong>
                    <ul>{version.items[0].meta.warnings.map((w: any, i: number) => (
                      <li key={i}>{w.source}: {w.code === "no_module_for_role" ? t("card.noModule", { role: t(`role.${w.role}`) }) : errorText({ code: w.code, params: w })}</li>
                    ))}</ul>
                  </div>
                )}
                {version.fresh
                  ? <DataEditor pid={pid} data={version.items[0].data as Record<string, any>} disabled={busy}
                      onSave={(d) => void act("edit", { data: d })}
                      onRegenerate={card.task === "script" && card.runnable ? (id) => void run(id) : undefined} />
                  : <DataView data={version.items[0].data} />}
                {(version.items[0].meta?.module || advanced) && (
                  <details className="meta">
                    <summary>{t("card.metadata")}</summary>
                    <dl className="data">
                      <div><dt>{t("card.module")}</dt><dd>{version.items[0].meta.module}</dd></div>
                      <div><dt>{t("card.model")}</dt><dd>{version.items[0].meta.model}</dd></div>
                      <div><dt>{t("card.seed")}</dt><dd>{String(version.items[0].meta.seed)}</dd></div>
                      {version.items[0].meta.attempts > 1 && <div><dt>{t("card.attempts")}</dt><dd>{version.items[0].meta.attempts}</dd></div>}
                      {version.items[0].meta.sources_used && <div><dt>{t("card.sourcesUsed")}</dt><dd>{version.items[0].meta.sources_used.map((x: any) => x.source).join(", ")}</dd></div>}
                      {version.items[0].meta.edited && <div><dt>{t("card.correctedMark")}</dt><dd>✓</dd></div>}
                    </dl>
                  </details>
                )}
              </>
            )}
            {card.kind === "job" && (
              <div className="items">
                {version.items.map((it) => (
                  <ItemView key={it.id} pid={pid} item={it} single={!card.foreach} advanced={advanced}
                    canRegenerate={Boolean(card.foreach) && version.fresh && !busy && card.runnable} onRegenerate={() => void run(it.id)} />
                ))}
              </div>
            )}
          </>
        )}
      </section>

      {card.versions.length > 1 && (
        <section className="versions">
          <h3>{t("card.versions")}</h3>
          <div className="version-list">
            {[...card.versions].reverse().map((n) => (
              <button key={n} className={n === card.current ? "selected" : ""} disabled={busy} onClick={() => void act("select", { n })}>
                {t("card.version", { n })}
                {n === card.current && <span className="tag">{t("card.shown")}</span>}
                {n === card.approved && <span className="tag ok">{t("card.approvedMark")}</span>}
              </button>
            ))}
          </div>
        </section>
      )}
    </main>
  );
}
