// Visual themes (SPEC 13): the whole look of an ad, chosen before the preset. All themes are shown by default,
// a category narrows the list. Every theme is drawn live on example data by the same renderer as the ads.
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "./api";
import { Strip } from "./Presets";
import type { SceneDoc } from "./scene/Scene";
import { useSystemFonts } from "./scene/Editor";
import { text, useStore } from "./store";
import type { Text } from "./types";

// A theme: named colours and typefaces, the base look of a scene and what every scene changes in it (SPEC 13).
export interface Theme { id: string; name: Text; category: string; photos?: string; colors: Record<string, string>; fonts: Record<string, string>; base: unknown; scenes: unknown; own?: boolean; sample?: SceneDoc }
export interface ThemeData { categories: { id: string; name: Text }[]; themes: Theme[] }

export function useThemes(): [ThemeData | null, () => void] {
  const { guard } = useStore();
  const [data, setData] = useState<ThemeData | null>(null);
  const refresh = () => void guard(() => api<ThemeData>("GET", "/themes")).then((d) => d && setData(d));
  useEffect(refresh, []); // eslint-disable-line react-hooks/exhaustive-deps
  return [data, refresh];
}

// A theme of the user's own is made from an existing one: its name, category, colours and typefaces change.
interface Draft { source: Theme; name: string; category: string; colors: Record<string, string>; fonts: Record<string, string> }
const fromDraft = ({ source: { sample: _sample, own, ...source }, name, ...rest }: Draft, lang: string) => ({ ...source, ...rest, id: own ? source.id : "", name: { [lang]: name, en: name } });

export default function Themes({ onUse }: { onUse: (id: string) => void }) {
  const { t, i18n } = useTranslation();
  const { guard } = useStore();
  const [data, refresh] = useThemes();
  const [category, setCategory] = useState("");     // "" = all themes, the default view
  const [draft, setDraft] = useState<Draft | null>(null);
  const [sample, setSample] = useState<SceneDoc | null>(null);
  const fonts = useSystemFonts();
  const lang = i18n.language.slice(0, 2);

  useEffect(() => {   // the theme being made is drawn as it changes
    if (!draft) { setSample(null); return; }
    const timer = window.setTimeout(() => void api<{ doc: SceneDoc }>("POST", "/themes/preview", fromDraft(draft, lang)).then((r) => setSample(r.doc)).catch(() => undefined), 200);
    return () => window.clearTimeout(timer);
  }, [draft, lang]);

  if (!data) return <div className="empty">{t("app.loading")}</div>;
  const shown = data.themes.filter((x) => !category || x.category === category);
  const save = async () => {
    const saved = await guard(() => api<Theme>("POST", "/themes", fromDraft(draft!, lang)));
    if (saved) { setDraft(null); refresh(); }
  };
  const set = (patch: Partial<Draft>) => setDraft({ ...draft!, ...patch });

  return (
    <main className="presets">
      <div className="row wrap presets-bar">
        <h2 className="grow">{t("themes.title")}</h2>
      </div>
      <div className="chips">
        <label className={`chip ${category === "" ? "on" : ""}`}><input type="radio" checked={category === ""} onChange={() => setCategory("")} />{t("themes.all", { n: data.themes.length })}</label>
        {data.categories.map((c) => (
          <label key={c.id} className={`chip ${category === c.id ? "on" : ""}`}><input type="radio" checked={category === c.id} onChange={() => setCategory(c.id)} />{text(c.name, c.id)}</label>
        ))}
      </div>
      {draft && (
        <section className="box creator theme-creator">
          <h3>{draft.source.own ? t("themes.edit") : t("themes.new")}</h3>
          {sample && <Strip doc={sample} />}
          <div className="creator-grid">
            <label>{t("models.endpointName")}<input value={draft.name} onChange={(e) => set({ name: e.target.value })} autoFocus /></label>
            <label>{t("presets.category")}<select value={draft.category} onChange={(e) => set({ category: e.target.value })}>{data.categories.map((c) => <option key={c.id} value={c.id}>{text(c.name, c.id)}</option>)}</select></label>
            {Object.entries(draft.colors).map(([key, value]) => (
              <label key={key}>{t(`themes.color.${key}`, key)}<input type="color" value={value} onChange={(e) => set({ colors: { ...draft.colors, [key]: e.target.value } })} /></label>
            ))}
            {Object.entries(draft.fonts).map(([key, value]) => (
              <label key={key}>{t(`themes.font.${key}`, key)}<select value={value} onChange={(e) => set({ fonts: { ...draft.fonts, [key]: e.target.value } })}>{(fonts.includes(value) ? fonts : [value, ...fonts]).map((f) => <option key={f} value={f}>{f}</option>)}</select></label>
            ))}
          </div>
          <div className="row wrap">
            <span className="grow" />
            <button className="primary" disabled={!draft.name.trim()} onClick={() => void save()}>{t("card.save")}</button>
            <button onClick={() => setDraft(null)}>{t("card.discard")}</button>
          </div>
        </section>
      )}
      <div className="preset-grid theme-grid">
        {shown.map((x) => (
          <article key={x.id} className="preset">
            {x.sample && <Strip doc={x.sample} />}
            <div className="title">{text(x.name, x.id)}</div>
            <div className="muted small">{text(data.categories.find((c) => c.id === x.category)?.name, x.category)}{x.own ? ` · ${t("presets.own")}` : ""}</div>
            <div className="row wrap">
              <button className="primary" onClick={() => onUse(x.id)}>{t("presets.use")}</button>
              <button onClick={() => setDraft({ source: x, name: text(x.name, x.id) + (x.own ? "" : ` (${t("presets.copy")})`), category: x.category, colors: x.colors, fonts: x.fonts })}>{x.own ? t("library.edit") : t("presets.duplicate")}</button>
              {x.own && <button onClick={() => void guard(() => api("DELETE", `/themes/${x.id}`)).then(refresh)}>{t("sources.remove")}</button>}
            </div>
          </article>
        ))}
      </div>
    </main>
  );
}
