import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { connectEvents } from "./api";
import Home from "./Home";
import Library from "./Library";
import Models from "./Models";
import Presets from "./Presets";
import Themes from "./Themes";
import { LANGUAGES } from "./i18n";
import ProjectScreen from "./ProjectScreen";
import { errorText, useStore } from "./store";

export default function App() {
  const { t } = useTranslation();
  const { meta, project, settings, error, connected, screen, setScreen } = useStore();
  const { init, setSettings, setError, closeProject, onEvent } = useStore();

  useEffect(() => {
    void init();
    return connectEvents(onEvent, (ok) => {
      const was = useStore.getState().connected;
      useStore.setState({ connected: ok });
      if (ok && !was) {
        void useStore.getState().refreshProject();
        void useStore.getState().refreshSide();
      }
    });
  }, [init, onEvent]);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">add-mixer</div>
        {project && (
          <>
            <button className="link" onClick={closeProject}>← {t("app.back")}</button>
            <div className="project-name" title={project.path}>{project.name}</div>
          </>
        )}
        <div className="spacer" />
        <button className={screen === "themes" ? "primary" : ""} onClick={() => setScreen(screen === "themes" ? "main" : "themes")}>
          {screen === "themes" ? `← ${t("app.close")}` : t("themes.title")}
        </button>
        <button className={screen === "presets" ? "primary" : ""} onClick={() => setScreen(screen === "presets" ? "main" : "presets")}>
          {screen === "presets" ? `← ${t("app.close")}` : t("presets.title")}
        </button>
        <button className={screen === "library" ? "primary" : ""} onClick={() => setScreen(screen === "library" ? "main" : "library")}>
          {screen === "library" ? `← ${t("app.close")}` : t("library.open")}
        </button>
        <button className={screen === "models" ? "primary" : ""} onClick={() => setScreen(screen === "models" ? "main" : "models")}>
          {screen === "models" ? `← ${t("app.close")}` : t("models.open")}
        </button>
        <label className="inline">
          {t("app.mode")}
          <select value={settings.ui_mode} onChange={(e) => void setSettings({ ui_mode: e.target.value as "simple" | "advanced" })}>
            <option value="simple">{t("app.simple")}</option>
            <option value="advanced">{t("app.advanced")}</option>
          </select>
        </label>
        <label className="inline">
          {t("app.language")}
          <select value={settings.language} onChange={(e) => void setSettings({ language: e.target.value })}>
            {Object.entries(LANGUAGES).map(([code, name]) => <option key={code} value={code}>{name}</option>)}
          </select>
        </label>
      </header>
      {!connected && <div className="banner warn">{t("app.disconnected")}</div>}
      {error && (
        <div className="banner error" role="alert">
          <div>
            <strong>{errorText(error)}</strong>
            {error.detail && settings.ui_mode === "advanced" && <pre className="detail">{error.detail}</pre>}
          </div>
          <button onClick={() => setError(null)}>{t("app.close")}</button>
        </div>
      )}
      {!meta ? <div className="empty">{t("app.loading")}</div> : screen === "models" ? <Models /> : screen === "library" ? <Library /> : screen === "themes" ? <Themes onUse={(id) => { closeProject(); useStore.setState({ chosenTheme: id, screen: "main" }); }} /> : screen === "presets" ? <Presets onUse={(id) => { closeProject(); useStore.setState({ chosenPreset: id, screen: "main" }); }} /> : project ? <ProjectScreen /> : <Home />}
    </div>
  );
}
