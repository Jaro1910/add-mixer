import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "./api";
import { usePresets } from "./Presets";
import { text, useStore } from "./store";
import { useThemes } from "./Themes";
import type { ProjectView } from "./types";

export default function Home() {
  const { t } = useTranslation();
  const { meta, recent, guard, openProject, loadRecent, chosenPreset, chosenTheme } = useStore();
  const [themes] = useThemes();
  const [presets] = usePresets(chosenTheme);
  const preset = chosenPreset ?? "";
  const theme = chosenTheme ?? "";
  const setTheme = (id: string) => useStore.setState({ chosenTheme: id || null });
  const [name, setName] = useState("");
  const [parent, setParent] = useState(meta?.default_projects_dir ?? "");
  const [path, setPath] = useState("");
  const canBrowse = Boolean(window.addmixer);

  useEffect(() => {
    void loadRecent();
  }, [loadRecent]);

  const open = async (p: string) => {
    const view = await guard(() => api<ProjectView>("POST", "/projects/open", { path: p }));
    if (view) openProject(view);
    else void loadRecent();
  };
  const create = async () => {
    const view = await guard(() => api<ProjectView>("POST", "/projects", { name, parent: parent || null, preset, theme }));
    if (view) useStore.setState({ chosenPreset: null, chosenTheme: null });
    if (view) openProject(view);
  };
  const browse = async (set: (v: string) => void, title: string) => {
    const picked = await window.addmixer?.pickFolder(title);
    if (picked) set(picked);
  };
  const remove = async (id: string) => {
    await guard(() => api("DELETE", `/projects/${id}`));
    void loadRecent();
  };

  return (
    <main className="home">
      <section className="box">
        <h2>{t("home.recent")}</h2>
        {recent.length === 0 && <p className="muted">{t("home.none")}</p>}
        <ul className="recent">
          {recent.map((r) => (
            <li key={r.id}>
              <div className="grow">
                <div className="title">{r.name}</div>
                <div className="muted small">{r.path}{!r.exists && <span className="bad"> — {t("home.missing")}</span>}</div>
              </div>
              <button className="primary" disabled={!r.exists} onClick={() => void open(r.path)}>{t("home.open")}</button>
              <button title={t("home.removeHint")} onClick={() => void remove(r.id)}>{t("home.remove")}</button>
            </li>
          ))}
        </ul>
      </section>
      <div className="column">
        <section className="box">
          <h2>{t("home.create")}</h2>
          <form onSubmit={(e) => { e.preventDefault(); void create(); }}>
            <label>{t("home.name")}<input value={name} onChange={(e) => setName(e.target.value)} autoFocus /></label>
            <label>{t("home.folder")}
              <div className="row">
                <input value={parent} onChange={(e) => setParent(e.target.value)} />
                {canBrowse && <button type="button" onClick={() => void browse(setParent, t("home.folder"))}>{t("home.browse")}</button>}
              </div>
            </label>
            <label>{t("home.theme")}
              <div className="row">
                <select className="grow" value={theme} onChange={(e) => setTheme(e.target.value)}>
                  <option value="">—</option>
                  {(themes?.categories ?? []).map((c) => (
                    <optgroup key={c.id} label={text(c.name, c.id)}>
                      {(themes?.themes ?? []).filter((x) => x.category === c.id).map((x) => <option key={x.id} value={x.id}>{text(x.name, x.id)}</option>)}
                    </optgroup>
                  ))}
                </select>
                <button type="button" onClick={() => useStore.getState().setScreen("themes")}>{t("home.browseThemes")}</button>
              </div>
            </label>
            <label>{t("home.preset")}
              <select value={preset} onChange={(e) => useStore.setState({ chosenPreset: e.target.value || null })}>
                <option value="">—</option>
                {(presets?.categories ?? []).map((c) => {
                  const list = (presets?.presets ?? []).filter((p) => p.category === c.id);
                  return list.length === 0 ? null : (
                    <optgroup key={c.id} label={text(c.name, c.id)}>
                      {list.map((p) => <option key={p.id} value={p.id} disabled={p.missing_roles.length > 0}>{text(p.name, p.id)}{p.missing_roles.length > 0 ? ` — ${t("presets.needs", { roles: p.missing_roles.map((r) => t(`role.${r}`)).join(", ") })}` : ""}</option>)}
                    </optgroup>
                  );
                })}
              </select>
            </label>
            <button type="button" onClick={() => useStore.getState().setScreen("presets")}>{t("home.browsePresets")}</button>
            <button className="primary" type="submit" disabled={!name.trim() || !preset || !theme}>{t("home.createButton")}</button>
            {Boolean(preset) && !theme && <span className="muted small">{t("home.themeFirst")}</span>}
          </form>
        </section>
        <section className="box">
          <h2>{t("home.openExisting")}</h2>
          <form onSubmit={(e) => { e.preventDefault(); void open(path); }}>
            <label>{t("home.path")}
              <div className="row">
                <input value={path} onChange={(e) => setPath(e.target.value)} />
                {canBrowse && <button type="button" onClick={() => void browse(setPath, t("home.path"))}>{t("home.browse")}</button>}
              </div>
            </label>
            <button type="submit" disabled={!path.trim()}>{t("home.openButton")}</button>
          </form>
        </section>
      </div>
    </main>
  );
}
