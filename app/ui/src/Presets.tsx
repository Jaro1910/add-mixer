// Presets (SPEC 13): chosen by category and by the preview of their scenes, built from blocks in the creator,
// duplicated, exported and imported as one file.
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api, uploadBytes } from "./api";
import { Scene } from "./scene/Scene";
import type { SceneDoc } from "./scene/Scene";
import { text, useStore } from "./store";
import type { Text } from "./types";

interface Block { id: string; kind: string; name: Text; recipe?: string }
interface PresetScene { block: string; layout: string; recipe: string | null; kind: string }
export interface PresetView {
  id: string; name: Text; category: string; ad_type: string; sound: string; scenes: PresetScene[];
  builtin: boolean; requires: string[]; missing_roles: string[]; sample?: SceneDoc; cards?: unknown[];
}
export interface PresetData {
  presets: PresetView[]; categories: { id: string; name: Text }[]; blocks: Record<string, Record<string, Block>>;
  scene_kinds: { id: string; name: Text }[]; effects: { id: string; name: Text; group: string }[];
  themes: { id: string; name: Text }[];
}
const SIZE = "1080x1920";
const SCALE = 0.1;

/** Presets drawn in a theme: the preview of a preset is the strip of its scenes on example data. */
export function usePresets(theme?: string | null): [PresetData | null, () => void] {
  const { guard } = useStore();
  const [data, setData] = useState<PresetData | null>(null);
  const refresh = () => void guard(() => api<PresetData>("GET", `/presets${theme ? `?theme=${encodeURIComponent(theme)}` : ""}`)).then((d) => d && setData(d));
  useEffect(refresh, [theme]); // eslint-disable-line react-hooks/exhaustive-deps
  return [data, refresh];
}

/** Example photos come from the program's own data, not from a project. */
const sampleUrl = (path: string) => `/api/${path}?token=${sessionStorage.getItem("addmixer-token") ?? ""}`;

export function Strip({ doc }: { doc: SceneDoc }) {
  return (
    <div className="scene-strip">
      {doc.pages.map((page) => (
        <div key={page.id} className="theme-preview" style={{ width: 1080 * SCALE, height: 1920 * SCALE }}>
          <div style={{ transform: `scale(${SCALE})`, transformOrigin: "0 0", width: 1080, height: 1920 }}>
            <Scene doc={doc} pageId={page.id} size={SIZE} url={sampleUrl} />
          </div>
        </div>
      ))}
    </div>
  );
}

type Draft = { id: string; name: string; category: string; sound: string; scenes: PresetScene[] };

export default function Presets({ onUse }: { onUse: (id: string) => void }) {
  const { t, i18n } = useTranslation();
  const { guard, setError } = useStore();
  const chosenTheme = useStore((st) => st.chosenTheme);
  const [data, refresh] = usePresets(chosenTheme);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [problems, setProblems] = useState<Record<string, string>[]>([]);
  const [newCat, setNewCat] = useState<string | null>(null);
  const [tab, setTab] = useState<string | null>(null);   // every category has its own tab (SPEC 13)
  const token = sessionStorage.getItem("addmixer-token") ?? "";
  if (!data) return <div className="empty">{t("app.loading")}</div>;
  const blocks = (kind: string) => Object.values(data.blocks[kind] ?? {});

  const start = (p?: PresetView) => {
    setProblems([]);
    setDraft(p ? { id: p.builtin ? "" : p.id, name: text(p.name, p.id) + (p.builtin ? ` (${t("presets.copy")})` : ""), category: p.category, sound: p.sound, scenes: p.scenes.map((s) => ({ ...s })) }
      : { id: "", name: "", category: data.categories[0].id, sound: "silent", scenes: [{ block: "product", layout: "text_bottom", recipe: null, kind: "photo_static" }] });
  };
  const save = async () => {
    if (!draft) return;
    setProblems([]);
    try {
      await api<PresetView>("POST", "/presets", { id: draft.id, name: { [i18n.language.slice(0, 2)]: draft.name, en: draft.name }, category: draft.category, sound: draft.sound, ad_type: "static", scenes: draft.scenes });
      setDraft(null); refresh();
    } catch (e: any) {
      if (e?.code === "preset_invalid" && Array.isArray(e.params?.problems)) setProblems(e.params.problems);
      else setError(e);
    }
  };
  const act = async (work: () => Promise<unknown>) => { await guard(work); refresh(); };
  const importFile = () => {
    const input = document.createElement("input");
    input.type = "file"; input.accept = ".ampreset,.zip";
    input.onchange = async () => {
      const f = input.files?.[0];
      if (!f) return;
      try {
        await uploadBytes<PresetView>("/presets/import", f);
        refresh();
      } catch (e: any) {
        if (e?.code === "preset_invalid" && Array.isArray(e.params?.problems)) { setProblems(e.params.problems); setDraft(null); } else setError(e);
      }
    };
    input.click();
  };
  const scene = (i: number, patch: Partial<PresetScene>) => setDraft({ ...draft!, scenes: draft!.scenes.map((s, j) => (j === i ? { ...s, ...patch } : s)) });
  const move = (i: number, by: number) => { const s = [...draft!.scenes]; const j = i + by; if (j < 0 || j >= s.length) return; [s[i], s[j]] = [s[j], s[i]]; setDraft({ ...draft!, scenes: s }); };
  const shown = tab ?? data.categories.find((c) => data.presets.some((p) => p.category === c.id))?.id ?? data.categories[0].id;
  const problemText = (p: Record<string, string>) => (i18n.exists(`presets.problem.${p.code}`) ? t(`presets.problem.${p.code}`, p) : p.code);

  return (
    <main className="presets">
      <div className="row wrap presets-bar">
        <h2 className="grow">{t("presets.title")}</h2>
        <button className="primary" onClick={() => start()}>{t("presets.new")}</button>
        <button onClick={importFile}>{t("presets.import")}</button>
      </div>
      {problems.length > 0 && (
        <div className="note error" role="alert"><strong>{t("presets.refused")}</strong>
          <ul>{problems.map((p, i) => <li key={i}>{problemText(p)}</li>)}</ul></div>
      )}
      {draft && (
        <section className="box creator">
          <h3>{draft.id ? t("presets.edit") : t("presets.new")}</h3>
          <div className="creator-grid">
            <label>{t("models.endpointName")}<input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} autoFocus /></label>
            <label>{t("presets.category")}
              <div className="row">
                <select className="grow" value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value })}>{data.categories.map((c) => <option key={c.id} value={c.id}>{text(c.name, c.id)}</option>)}</select>
                <button type="button" title={t("presets.newCategory")} onClick={() => setNewCat(newCat === null ? "" : null)}>+</button>
              </div>
              {newCat !== null && (
                <div className="row add-inline">
                  <input className="grow" placeholder={t("presets.newCategory")} value={newCat} onChange={(e) => setNewCat(e.target.value)} />
                  <button type="button" className="primary" disabled={!newCat.trim()} onClick={() => void guard(() => api<{ id: string }>("POST", "/preset-categories", { name: newCat })).then((c) => { if (c) { setNewCat(null); setDraft({ ...draft, category: c.id }); refresh(); } })}>{t("models.add")}</button>
                </div>
              )}
            </label>
            <label>{t("presets.adType")}<select value="static" disabled><option value="static">{t("presets.static")}</option></select></label>
            <label>{t("presets.sound")}<select value={draft.sound} onChange={(e) => setDraft({ ...draft, sound: e.target.value })}>{blocks("sound").map((b) => <option key={b.id} value={b.id}>{text(b.name, b.id)}</option>)}</select></label>
          </div>
          <h4>{t("presets.scenes")}</h4>
          {draft.scenes.map((s, i) => (
            <div key={i} className="creator-scene">
              <strong>{i + 1}</strong>
              <label>{t("presets.sceneBlock")}<select value={s.block} onChange={(e) => scene(i, { block: e.target.value, recipe: null })}>{blocks("scene").map((b) => <option key={b.id} value={b.id}>{text(b.name, b.id)}</option>)}</select></label>
              <label>{t("presets.sceneKind")}<select value={s.kind} onChange={(e) => scene(i, { kind: e.target.value })}>{data.scene_kinds.map((k) => <option key={k.id} value={k.id}>{text(k.name, k.id)}</option>)}</select></label>
              <label>{t("presets.layout")}<select value={s.layout} onChange={(e) => scene(i, { layout: e.target.value })}>{blocks("layout").map((b) => <option key={b.id} value={b.id}>{text(b.name, b.id)}</option>)}</select></label>
              <label className="grow">{t("presets.recipe")}<input value={s.recipe ?? ""} placeholder={data.blocks.scene[s.block]?.recipe} onChange={(e) => scene(i, { recipe: e.target.value || null })} /></label>
              <button title={t("editor.up")} onClick={() => move(i, -1)}>↑</button>
              <button title={t("editor.down")} onClick={() => move(i, 1)}>↓</button>
              <button disabled={draft.scenes.length === 1} onClick={() => setDraft({ ...draft, scenes: draft.scenes.filter((_, j) => j !== i) })}>{t("sources.remove")}</button>
            </div>
          ))}
          <div className="row wrap">
            <button onClick={() => setDraft({ ...draft, scenes: [...draft.scenes, { block: "cta", layout: "text_center", recipe: null, kind: "product_photo" }] })}>+ {t("presets.addScene")}</button>
            <span className="grow" />
            <button className="primary" disabled={!draft.name.trim()} onClick={() => void save()}>{t("card.save")}</button>
            <button onClick={() => setDraft(null)}>{t("card.discard")}</button>
          </div>
        </section>
      )}
      <div className="preset-layout">
        <nav className="category-tabs" role="tablist" aria-orientation="vertical">
          {data.categories.map((c) => (
            <button key={c.id} role="tab" aria-selected={c.id === shown} className={c.id === shown ? "selected" : ""} onClick={() => setTab(c.id)}>
              <span className="grow">{text(c.name, c.id)}</span><span className="muted small">{data.presets.filter((p) => p.category === c.id).length}</span>
            </button>
          ))}
        </nav>
        <section className="preset-category grow" role="tabpanel">
          <div className="preset-grid">
              {data.presets.filter((p) => p.category === shown).map((p) => {
              const missing = p.missing_roles.length > 0;
              return (
                <article key={p.id} className={`preset ${missing ? "greyed" : ""}`}>
                  {p.sample && <Strip doc={p.sample} />}
                  <div className="title">{text(p.name, p.id)}</div>
                  <div className="muted small">{p.scenes.map((s) => text(data.scene_kinds.find((k) => k.id === s.kind)?.name, s.kind)).join(" → ")}{!p.builtin && ` · ${t("presets.own")}`}</div>
                  {missing && <div className="bad small">{t("presets.needs", { roles: p.missing_roles.map((r) => t(`role.${r}`)).join(", ") })}</div>}
                  <div className="row wrap">
                    <button className="primary" disabled={missing} onClick={() => onUse(p.id)}>{t("presets.use")}</button>
                    {p.builtin ? <button onClick={() => void act(() => api("POST", `/presets/${p.id}/duplicate`))}>{t("presets.duplicate")}</button>
                      : <button onClick={() => start(p)}>{t("library.edit")}</button>}
                    <a className="button" href={`/api/presets/${p.id}/export?token=${token}`} download={`${p.id}.ampreset`}>{t("presets.export")}</a>
                    {!p.builtin && <button onClick={() => void act(() => api("DELETE", `/presets/${p.id}`))}>{t("sources.remove")}</button>}
                  </div>
                </article>
              );
            })}
          </div>
        </section>
      </div>
    </main>
  );
}
