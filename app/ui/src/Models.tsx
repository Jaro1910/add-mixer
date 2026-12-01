import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "./api";
import { errorText, text, useStore } from "./store";
import type { InstallPlan, Job, ModuleRow, Modules, SystemScan } from "./types";

const gb = (mb: number) => (mb / 1024).toFixed(mb < 10240 ? 1 : 0);

function InstallDialog({ module, onClose }: { module: ModuleRow; onClose: () => void }) {
  const { t } = useTranslation();
  const { guard, jobs } = useStore();
  const [plan, setPlan] = useState<InstallPlan | null>(null);
  const [accepted, setAccepted] = useState(false);
  const [have, setHave] = useState(false);
  const [path, setPath] = useState("");
  const [verify, setVerify] = useState(true);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [jobId, setJobId] = useState<string | null>(null);
  const [testId, setTestId] = useState<string | null>(null);
  const job = jobs.find((j) => j.id === jobId);
  const test = jobs.find((j) => j.id === testId);
  const [ownEnv, setOwnEnv] = useState("");

  useEffect(() => {
    void guard(() => api<InstallPlan>("GET", `/modules/${module.id}/plan`)).then((p) => { if (p) { setPlan(p); setAnswers(p.answers); } });
  }, [module.id, guard]);

  const start = async () => {
    const j = await guard(() => api<Job>("POST", `/modules/${module.id}/install`, {
      accept_license: accepted, weights_path: have ? path : null, verify_existing: verify, answers,
      existing_python: ownEnv.trim() || null,
    }));
    if (j) setJobId(j.id);
  };
  const runTest = async () => {
    const j = await guard(() => api<Job>("POST", `/modules/${module.id}/test`));
    if (j) setTestId(j.id);
  };
  const running = job && (job.state === "queued" || job.state === "running");
  const lowDisk = plan !== null && !have && plan.download_mb > plan.disk_free_mb;
  const canStart = plan !== null && (!plan.license || accepted) && (!have || path.trim() !== "") && !lowDisk && !running && job?.state !== "done";

  return (
    <div className="modal-back" role="dialog" aria-modal="true">
      <div className="modal">
        <h2>{t("models.wizard", { name: module.name })}</h2>
        {!plan ? <p className="muted">{t("app.loading")}</p> : (
          <>
            <p className={`note ${plan.fits_gpu ? "" : "warn"}`}>{plan.fits_gpu ? t("models.fitsYes") : t("models.fitsNo")}</p>
            <p className="small">{t("models.disk", { need: gb(have ? 0 : plan.disk_needed_mb), free: gb(plan.disk_free_mb), path: plan.storage })}
              {lowDisk && <span className="bad"> {t("models.diskLow")}</span>}</p>
            {plan.license && (
              <section>
                <h3>{t("models.license", { name: plan.license.name })}</h3>
                {plan.license.note && Object.keys(plan.license.note).length > 0
                  ? <p className="note">{text(plan.license.note, "")}</p>
                  : plan.license.commercial_use === false && <p className="note warn">{t("models.licenseNonCommercial")}</p>}
                {plan.license_text && <pre className="license">{plan.license_text}</pre>}
                {plan.license.url && <a href={plan.license.url} target="_blank" rel="noreferrer">{plan.license.url}</a>}
                <label className="check"><input type="checkbox" checked={accepted} onChange={(e) => setAccepted(e.target.checked)} />{t("models.accept")}</label>
              </section>
            )}
            {plan.needs_environment && (
              <section>
                <h3>{t("models.environment")}</h3>
                <label>{t("models.ownEnvironment")}
                  <input value={ownEnv} placeholder={t("models.ownEnvironmentHint")} onChange={(e) => setOwnEnv(e.target.value)} />
                </label>
              </section>
            )}
            {plan.weights_files > 0 && (
              <section>
                <h3>{t("models.weights")}</h3>
                <label className="check"><input type="radio" checked={!have} onChange={() => setHave(false)} />{t("models.download", { gb: gb(plan.download_mb) })}</label>
                <label className="check"><input type="radio" checked={have} onChange={() => setHave(true)} />{t("models.have")}</label>
                {have && (
                  <>
                    <label>{t("models.weightsFolder")}
                      <div className="row">
                        <input value={path} onChange={(e) => setPath(e.target.value)} />
                        {window.addmixer && <button type="button" onClick={async () => { const p = await window.addmixer!.pickFolder(t("models.weightsFolder")); if (p) setPath(p); }}>{t("home.browse")}</button>}
                      </div>
                    </label>
                    <label className="check"><input type="checkbox" checked={verify} onChange={(e) => setVerify(e.target.checked)} />{t("models.verify")}</label>
                  </>
                )}
              </section>
            )}
            {plan.questions.length > 0 && (
              <section>
                {plan.questions.map((q) => (
                  <label key={q.id}>{text(q.label, q.id)}
                    <input value={answers[q.id] ?? ""} onChange={(e) => setAnswers({ ...answers, [q.id]: e.target.value })} />
                  </label>
                ))}
              </section>
            )}
            {job && (
              <section>
                {running && <><div className="progress"><span style={{ width: `${Math.round(job.progress * 100)}%` }} /></div>
                  <div className="muted small">{t("models.installing")} {Math.round(job.progress * 100)}% {job.message}</div></>}
                {job.state === "failed" && job.error && <div className="note error"><strong>{errorText(job.error)}</strong>{job.error.detail && <pre className="detail">{job.error.detail}</pre>}</div>}
                {job.state === "done" && <p className="note ok-note">{t("models.done")}</p>}
              </section>
            )}
            {test && (
              <section>
                {(test.state === "queued" || test.state === "running") && <><div className="progress"><span style={{ width: `${Math.round(test.progress * 100)}%` }} /></div><div className="muted small">{t("models.testing")}</div></>}
                {test.state === "done" && <p className="note ok-note">{t("models.testOk")}</p>}
                {test.state === "failed" && test.error && <div className="note error"><strong>{errorText(test.error)}</strong>{test.error.detail && <pre className="detail">{test.error.detail}</pre>}</div>}
              </section>
            )}
          </>
        )}
        <div className="actions end">
          {running && <button onClick={() => void guard(() => api("POST", `/jobs/${job!.id}/cancel`))}>{t("card.cancel")}</button>}
          {job?.state === "done" && module.has_test && !test && <button className="primary" onClick={() => void runTest()}>{t("models.runTest")}</button>}
          {job?.state !== "done" && <button className="primary" disabled={!canStart} onClick={() => void start()}>{t("models.start")}</button>}
          <button onClick={onClose}>{t("app.close")}</button>
        </div>
      </div>
    </div>
  );
}

function RemoveDialog({ module, onClose }: { module: ModuleRow; onClose: () => void }) {
  const { t } = useTranslation();
  const { guard, refreshSide } = useStore();
  const [del, setDel] = useState(false);
  const own = module.install?.weights_source === "existing";
  const remove = async () => {
    await guard(() => api("DELETE", `/modules/${module.id}?delete_weights=${del}`));
    await refreshSide();
    onClose();
  };
  return (
    <div className="modal-back" role="dialog" aria-modal="true">
      <div className="modal small-modal">
        <h2>{t("models.removeTitle", { name: module.name })}</h2>
        {!module.endpoint && <p>{t("models.removeText")}</p>}
        {module.install?.weights_source === "download" && <label className="check"><input type="checkbox" checked={del} onChange={(e) => setDel(e.target.checked)} />{t("models.deleteWeights")}</label>}
        {own && <p className="muted small">{t("models.ownWeightsKept")}</p>}
        <div className="actions end">
          <button className="danger" onClick={() => void remove()}>{t("models.remove").replace("…", "")}</button>
          <button onClick={onClose}>{t("app.close")}</button>
        </div>
      </div>
    </div>
  );
}

interface ApiModels { providers: Record<string, { id: string; name: string; model: string }[]>; chosen: Record<string, { provider: string; model: string }> }

/** A role served by a provider's API instead of a model on this computer: provider, model name, key. */
function ApiRole({ role, view, onChange }: { role: string; view: ApiModels; onChange: (v: ApiModels) => void }) {
  const { t } = useTranslation();
  const { guard, refreshSide } = useStore();
  const providers = view.providers[role] ?? [], chosen = view.chosen[role];
  const [on, setOn] = useState(Boolean(chosen));
  const [provider, setProvider] = useState(chosen?.provider ?? providers[0]?.id ?? "");
  const [model, setModel] = useState(chosen?.model ?? "");
  const [key, setKey] = useState("");
  const done = (v?: ApiModels) => { if (v) { onChange(v); setKey(""); void refreshSide(); } };
  const toggle = (next: boolean) => {
    setOn(next);
    if (!next && chosen) void guard(() => api<ApiModels>("DELETE", `/api-models/${role}`)).then(done);
  };
  if (providers.length === 0) return null;
  const kept = chosen?.provider === provider;
  return (
    <div className="api-role">
      <label className="check"><input type="checkbox" checked={on} onChange={(e) => toggle(e.target.checked)} />{t("models.api")}</label>
      {on && (
        <form className="row" onSubmit={(e) => { e.preventDefault(); void guard(() => api<ApiModels>("PUT", `/api-models/${role}`, { provider, model, api_key: key })).then(done); }}>
          <select value={provider} aria-label={t("models.apiProvider")} onChange={(e) => setProvider(e.target.value)}>
            {providers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
          <input className="grow" value={model} aria-label={t("models.apiModel")}
            placeholder={providers.find((p) => p.id === provider)?.model || t("models.apiModel")} onChange={(e) => setModel(e.target.value)} />
          <input className="grow" type="password" autoComplete="off" value={key} aria-label={t("models.apiKey")}
            placeholder={kept ? t("models.apiKeyKept") : t("models.apiKey")} onChange={(e) => setKey(e.target.value)} />
          <button type="submit" disabled={!model.trim() || (!key.trim() && !kept)}>{t("card.save")}</button>
        </form>
      )}
    </div>
  );
}

export default function Models() {
  const { t } = useTranslation();
  const { modules, meta, guard, refreshSide, settings, setSettings, jobs, gpu } = useStore();
  const [scan, setScan] = useState<SystemScan | null>(null);
  const [installing, setInstalling] = useState<ModuleRow | null>(null);
  const [removing, setRemoving] = useState<ModuleRow | null>(null);
  const [profile, setProfile] = useState("");
  const [storage, setStorage] = useState<string | null>(null);
  const [apiModels, setApiModels] = useState<ApiModels | null>(null);
  const emptyEp = { kind: "addmixer", name: "", url: "", vram_mb: 0, model: "", api_key: "", vision: false };
  const [ep, setEp] = useState(emptyEp);
  const [epModels, setEpModels] = useState<string[] | null>(null);
  const probeEp = () => void guard(() => api<{ url: string; models: string[] }>("POST", "/endpoints/probe", { kind: ep.kind, url: ep.url, api_key: ep.api_key }))
    .then((r) => { if (r) { setEpModels(r.models); setEp((e) => ({ ...e, url: r.url, model: e.model || (r.models.length === 1 ? r.models[0] : "") })); } });

  const rescan = () => void guard(() => api<SystemScan>("GET", "/system")).then((s) => s && setScan(s));
  useEffect(() => {
    rescan();
    void refreshSide();
    void guard(() => api<ApiModels>("GET", "/api-models")).then((v) => v && setApiModels(v));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (!modules || !meta) return <div className="empty">{t("app.loading")}</div>;
  const setModules = (m?: Modules) => m && useStore.setState({ modules: m });
  const saveStorage = async () => {
    await setSettings({ storage_dir: storage?.trim() || null });
    setStorage(null);
    rescan();
  };

  const row = (m: ModuleRow) => {
    const test = jobs.find((j) => j.kind === "test" && j.module_id === m.id);  // jobs are newest first
    const testing = test?.state === "queued" || test?.state === "running";
    return (
    <div key={m.id} className="module wide">
      <div className="row">
        <span className="title grow">{m.name}</span>
        {m.endpoint ? <span className="badge ready">{t("models.endpointTag")}</span>
          : <span className={`badge ${m.installed ? "approved" : ""}`}>{m.installed ? t("models.installed") : t("models.notInstalled")}</span>}
      </div>
      <div className="muted small">
        {m.roles.map((r) => t(`role.${r}`)).join(", ")}
        {m.vram_mb > 0 && <> · {t("models.vramParts", { parts: m.vram_parts_mb.join(" + ") })} {m.vram_parts_mb.length > 1 && t("models.vramSplit", { n: m.vram_parts_mb.length })}</>}
        {m.endpoint && <> · {m.endpoint}{m.endpoint_model ? ` (${m.endpoint_model})` : ""}</>}
        {settings.ui_mode === "advanced" && <> · {m.id} v{m.version}</>}
      </div>
      {m.license && <div className="small">{m.license.name} — <span className={m.license.commercial_use === false ? "bad" : "ok"}>{m.license.note && Object.keys(m.license.note).length ? "" : m.license.commercial_use === false ? t("models.commercialNo") : m.license.commercial_use ? t("models.commercialYes") : ""}</span>{m.license.note && <span className="muted"> {text(m.license.note, "")}</span>}</div>}
      {m.install?.weights_source && <div className="muted small">{t("models.lastInstall", { source: t(m.install.weights_source === "download" ? "models.sourceDownload" : "models.sourceExisting") })}{m.install.weights_dir ? ` (${m.install.weights_dir})` : ""}</div>}
      <div className="row">
        {m.needs_install && !m.installed && <button className="primary" onClick={() => setInstalling(m)}>{t("models.install")}</button>}
        {m.installed && m.has_test && <button disabled={testing} onClick={() => void guard(() => api("POST", `/modules/${m.id}/test`))}>{t("models.test")}</button>}
        {m.running && <button onClick={() => void guard(() => api("POST", `/modules/${m.id}/unload`))}>{t("models.stop")}</button>}
        {(m.endpoint || (m.needs_install && m.installed)) && <button onClick={() => setRemoving(m)}>{t("models.remove")}</button>}
      </div>
      {m.gpu_choice && (
        <div className="row small">
          <span>{t("models.gpuChoice")}</span>
          {gpu.filter((g) => g.index !== null).map((g) => {
            const chosen = m.gpus ?? [];
            const on = chosen.includes(g.index!);
            const next = on ? chosen.filter((i) => i !== g.index) : [...chosen, g.index!];
            return (
              <label key={g.index} className="check">
                <input type="checkbox" checked={on} disabled={testing || (on && chosen.length === 1)}
                  onChange={() => void guard(() => api<Modules>("POST", `/modules/${m.id}/gpus`, { gpus: next })).then(setModules)} />
                {g.index}: {g.name.replace("NVIDIA GeForce ", "")}
              </label>
            );
          })}
        </div>
      )}
      {testing && <><div className="progress"><span style={{ width: `${Math.round(test!.progress * 100)}%` }} /></div>
        <div className="muted small">{t(test!.state === "queued" ? "models.testQueued" : "models.testing")} {test!.message}</div></>}
      {test?.state === "done" && <p className="note ok-note">{t("models.testOk")}</p>}
      {test?.state === "cancelled" && <p className="note">{t("models.testCancelled")}</p>}
      {test?.state === "failed" && test.error && <div className="note error"><strong>{errorText(test.error)}</strong>{test.error.detail && <pre className="detail">{test.error.detail}</pre>}</div>}
    </div>
    );
  };

  return (
    <main className="models">
      <div className="column">
        <section className="box">
          <h2>{t("models.system")}</h2>
          {scan && (
            <dl className="data">
              <div><dt>{t("models.os")}</dt><dd>{scan.os.system} {scan.os.release} ({scan.os.machine})</dd></div>
              <div><dt>GPU</dt><dd>{scan.gpus.length === 0 ? t("models.noGpu") : scan.gpus.map((g) => <div key={g.index}>{t("models.gpuLine", { name: g.name, total: g.total_mb, used: g.used_mb })}</div>)}</dd></div>
              <div><dt>{t("models.driver")}</dt><dd>{scan.driver ?? "—"}</dd></div>
              <div><dt>{t("models.programs")}</dt><dd>
                <div>uv: {scan.programs.uv ?? <span className="bad">{t("models.missing")} — {t("models.uvHint")}</span>}</div>
                <div>FFmpeg: {scan.programs.ffmpeg ?? <span className="bad">{t("models.missing")}</span>}</div>
              </dd></div>
              <div><dt>{t("models.storage")}</dt><dd>
                {storage === null ? (
                  <div className="row"><span className="grow">{scan.storage.path} — {t("models.free", { gb: gb(scan.storage.free_mb) })}</span>
                    <button onClick={() => setStorage(settings.storage_dir ?? scan.storage.path)}>{t("models.change")}</button></div>
                ) : (
                  <div className="row"><input value={storage} onChange={(e) => setStorage(e.target.value)} />
                    {window.addmixer && <button onClick={async () => { const p = await window.addmixer!.pickFolder(t("models.storage")); if (p) setStorage(p); }}>{t("home.browse")}</button>}
                    <button className="primary" onClick={() => void saveStorage()}>{t("card.save")}</button></div>
                )}
              </dd></div>
            </dl>
          )}
        </section>
        <section className="box">
          <h2>{t("models.roles")}</h2>
          <p className="muted small">{t("models.apiHint")}</p>
          {meta.roles.map((role) => {
            const options = modules.modules.filter((m) => m.roles.includes(role) && m.installed);
            return (
              <div key={role} className="role">
              <label className="role-row">
                <span>{t(`role.${role}`)}</span>
                {options.length === 0 ? <span className="bad small">{t("models.noneInstalled")}</span> : (
                  <select value={modules.active[role] ?? ""} onChange={(e) => void guard(() => api<Modules>("PUT", `/active/${role}`, { name: e.target.value })).then(setModules)}>
                    {options.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
                  </select>
                )}
              </label>
              {apiModels && <ApiRole role={role} view={apiModels} onChange={setApiModels} />}
              </div>
            );
          })}
        </section>
        <section className="box">
          <h2>{t("models.profiles")}</h2>
          <p className="muted small">{t("models.profilesHint")}</p>
          {Object.keys(modules.profiles).length === 0 && <p className="muted">{t("models.noProfiles")}</p>}
          {Object.keys(modules.profiles).map((name) => (
            <div key={name} className="row profile">
              <span className="grow title">{name}</span>
              <button className="primary" onClick={() => void guard(() => api<Modules>("POST", "/profiles/apply", { name })).then(setModules)}>{t("models.apply")}</button>
              <button onClick={() => void guard(() => api<Modules>("DELETE", `/profiles/${encodeURIComponent(name)}`)).then(setModules)}>{t("models.delete")}</button>
            </div>
          ))}
          <form className="row" onSubmit={(e) => { e.preventDefault(); void guard(() => api<Modules>("POST", "/profiles", { name: profile })).then((m) => { setModules(m); if (m) setProfile(""); }); }}>
            <input placeholder={t("models.profileName")} value={profile} onChange={(e) => setProfile(e.target.value)} />
            <button type="submit" disabled={!profile.trim()}>{t("models.saveProfile")}</button>
          </form>
        </section>
      </div>
      <div className="column">
        <section className="box">
          <h2>{t("models.available")}</h2>
          <div className="module-list">{modules.modules.map(row)}</div>
        </section>
        <section className="box">
          <h2>{t("models.endpoint")}</h2>
          <p className="muted small">{t("models.endpointHint")}</p>
          <form onSubmit={(e) => { e.preventDefault(); void guard(() => api("POST", "/endpoints", ep)).then((r) => { if (r) { setEp(emptyEp); setEpModels(null); void refreshSide(); } }); }}>
            <label>{t("models.endpointKind")}
              <select value={ep.kind} onChange={(e) => { setEp({ ...emptyEp, kind: e.target.value, name: ep.name }); setEpModels(null); }}>
                {["addmixer", "openai", "ollama"].map((k) => <option key={k} value={k}>{t(`models.endpointKind_${k}`)}</option>)}
              </select></label>
            <label>{ep.kind === "addmixer" ? t("models.endpointUrl") : t(`models.endpointUrl_${ep.kind}`)}<input value={ep.url} onChange={(e) => setEp({ ...ep, url: e.target.value })} /></label>
            {ep.kind === "openai" && <label>{t("models.endpointKey")}<input type="password" autoComplete="off" value={ep.api_key} onChange={(e) => setEp({ ...ep, api_key: e.target.value })} /></label>}
            {ep.kind !== "addmixer" && <>
              <label>{t("models.endpointModel")}
                <div className="row"><input className="grow" list="ep-models" value={ep.model} onChange={(e) => setEp({ ...ep, model: e.target.value })} />
                  <button type="button" disabled={!ep.url.trim()} onClick={probeEp}>{t("models.endpointCheck")}</button></div>
                <datalist id="ep-models">{(epModels ?? []).map((m) => <option key={m} value={m} />)}</datalist></label>
              {epModels && <p className="muted small">{t("models.endpointFound", { n: epModels.length })}</p>}
              <label className="check"><input type="checkbox" checked={ep.vision} onChange={(e) => setEp({ ...ep, vision: e.target.checked })} />{t("models.endpointVision")}</label>
            </>}
            <label>{t("models.endpointName")}<input value={ep.name} onChange={(e) => setEp({ ...ep, name: e.target.value })} /></label>
            <label>{t("models.endpointVram")}<input inputMode="numeric" value={ep.vram_mb} onChange={(e) => setEp({ ...ep, vram_mb: Number(e.target.value) || 0 })} /></label>
            <button type="submit" disabled={!ep.url.trim()}>{t("models.add")}</button>
          </form>
        </section>
      </div>
      {installing && <InstallDialog module={installing} onClose={() => { setInstalling(null); void refreshSide(); }} />}
      {removing && <RemoveDialog module={removing} onClose={() => setRemoving(null)} />}
    </main>
  );
}
