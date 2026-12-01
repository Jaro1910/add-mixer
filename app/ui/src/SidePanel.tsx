import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "./api";
import { errorText, text, useStore } from "./store";

export default function SidePanel() {
  const { t } = useTranslation();
  const { jobs, gpu, modules, project, guard, refreshSide, settings } = useStore();
  const [tab, setTab] = useState<"queue" | "gpu" | "modules">("queue");
  const activeJobs = jobs.filter((j) => j.state === "queued" || j.state === "running").length;

  useEffect(() => {
    void refreshSide();
  }, [tab, refreshSide]);

  const name = (id: string) => modules?.modules.find((m) => m.id === id)?.name ?? id;
  const label = (j: (typeof jobs)[number]) => {
    if (j.kind === "test" || j.kind === "install") return `${t(`jobKind.${j.kind}`)}: ${name(j.module_id)}`;
    const card = project?.id === j.project_id ? project.cards.find((c) => c.id === j.card_id) : undefined;
    return text(card?.title, j.card_id ?? "") + (j.item_id ? ` · ${j.item_id}` : "");
  };
  return (
    <aside className="side">
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "queue"} onClick={() => setTab("queue")}>{t("panel.queue")}{activeJobs > 0 && <span className="count">{activeJobs}</span>}</button>
        <button role="tab" aria-selected={tab === "gpu"} onClick={() => setTab("gpu")}>{t("panel.gpu")}</button>
        <button role="tab" aria-selected={tab === "modules"} onClick={() => setTab("modules")}>{t("panel.modules")}</button>
      </div>

      {tab === "queue" && (
        <div className="side-body">
          {jobs.length === 0 && <p className="muted">{t("panel.noJobs")}</p>}
          {jobs.slice(0, 40).map((j) => (
            <div key={j.id} className={`job ${j.state}`}>
              <div className="row">
                <span className="grow title">{label(j)}</span>
                <span className={`badge job-${j.state}`}>{t(`jobState.${j.state}`)}</span>
              </div>
              <div className="muted small">{t(`role.${j.role}`)}{j.device ? ` · ${j.device}` : ""}</div>
              {(j.state === "running" || j.state === "queued") && (
                <div className="row">
                  <div className="progress grow"><span style={{ width: `${Math.round(j.progress * 100)}%` }} /></div>
                  <button disabled={j.cancel_requested} onClick={() => void guard(() => api("POST", `/jobs/${j.id}/cancel`))}>{t("card.cancel")}</button>
                </div>
              )}
              {j.error && <div className="bad small">{errorText(j.error)}</div>}
            </div>
          ))}
        </div>
      )}

      {tab === "gpu" && (
        <div className="side-body">
          {gpu.map((g) => (
            <div key={g.position} className="gpu">
              <div className="title">{g.index === null ? t("panel.cpu") : `${g.index}: ${g.name}`}</div>
              {g.index !== null && (
                <>
                  <div className="progress"><span style={{ width: `${Math.min(100, Math.round((g.reserved_mb / Math.max(1, g.total_mb)) * 100))}%` }} /></div>
                  <div className="muted small">{t("panel.reserved", { used: g.reserved_mb, total: g.total_mb })}</div>
                  {g.real_used_mb !== null && <div className="muted small">{t("panel.realUsed", { used: g.real_used_mb })}</div>}
                </>
              )}
              <div className="small">{t("panel.loaded")}: {g.loaded.length === 0 ? <span className="muted">{t("panel.nothingLoaded")}</span> : null}</div>
              <ul className="plain small">
                {g.loaded.map((l) => <li key={l.module}>{name(l.module)} — {l.vram_mb} MB</li>)}
              </ul>
              {g.busy_with && <div className="small">{t("panel.busy", { module: name(g.busy_with) })}</div>}
              {g.waiting > 0 && <div className="small">{t("panel.waiting", { n: g.waiting })}</div>}
            </div>
          ))}
        </div>
      )}

      {tab === "modules" && modules && (
        <div className="side-body">
          {modules.modules.map((m) => {
            if (!m.installed) return null;
            const activeFor = m.roles.filter((r) => modules.active[r] === m.id);
            return (
              <div key={m.id} className="module">
                <div className="title">{m.name}</div>
                <div className="muted small">
                  {settings.ui_mode === "advanced" && <>{m.id} · v{m.version} · </>}
                  {t("panel.vram", { mb: m.vram_mb })} · {m.running ? t("panel.running") : t("panel.stopped")}
                </div>
                <div className="small">{t("panel.roles")}: {m.roles.map((r) => t(`role.${r}`)).join(", ")}</div>
                {activeFor.length > 0 && <div className="small ok">{t("panel.active")}: {activeFor.map((r) => t(`role.${r}`)).join(", ")}</div>}
                <div className="row">
                  {m.has_test && <button onClick={() => { setTab("queue"); void guard(() => api("POST", `/modules/${m.id}/test`)); }}>{t("panel.runTest")}</button>}
                  {m.running && <button onClick={() => void guard(() => api("POST", `/modules/${m.id}/unload`))}>{t("panel.unload")}</button>}
                </div>
              </div>
            );
          })}
          {modules.problems.length > 0 && (
            <div className="note error">
              <strong>{t("panel.manifestProblems")}</strong>
              {modules.problems.map((p) => <pre key={p.path} className="detail">{p.path}{"\n"}{p.detail}</pre>)}
            </div>
          )}
        </div>
      )}
    </aside>
  );
}
