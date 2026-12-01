import { create } from "zustand";
import { api, ApiError } from "./api";
import i18n from "./i18n";
import type { Gpu, Job, Lists, Meta, Modules, ProjectView, Recent, Settings } from "./types";

interface State {
  meta: Meta | null;
  settings: Settings;
  recent: Recent[];
  project: ProjectView | null;
  selected: string | null;
  screen: "main" | "models" | "library" | "presets" | "themes";
  setScreen: (s: "main" | "models" | "library" | "presets" | "themes") => void;
  chosenPreset: string | null;
  chosenTheme: string | null;
  jobs: Job[];
  gpu: Gpu[];
  modules: Modules | null;
  lists: Lists | null;
  error: ApiError | null;
  connected: boolean;
  init: () => Promise<void>;
  guard: <T>(work: () => Promise<T>) => Promise<T | undefined>;
  setError: (e: ApiError | null) => void;
  setSettings: (patch: Partial<Settings>) => Promise<void>;
  loadRecent: () => Promise<void>;
  openProject: (view: ProjectView) => void;
  closeProject: () => void;
  refreshProject: () => Promise<void>;
  refreshSide: () => Promise<void>;
  select: (cardId: string) => void;
  onEvent: (e: any) => void;
}

export const useStore = create<State>((set, get) => ({
  meta: null,
  settings: { language: "en", ui_mode: "simple" },
  recent: [],
  project: null,
  selected: null,
  screen: "main",
  setScreen: (screen) => set({ screen }),
  jobs: [],
  gpu: [],
  modules: null,
  chosenPreset: null,
  chosenTheme: null,
  lists: null,
  error: null,
  connected: true,

  guard: async (work) => {
    try {
      return await work();
    } catch (e) {
      set({ error: e instanceof ApiError ? e : new ApiError("unknown", String(e)) });
      return undefined;
    }
  },
  setError: (error) => set({ error }),

  init: async () => {
    await get().guard(async () => {
      const [meta, settings] = await Promise.all([api<Meta>("GET", "/meta"), api<Settings>("GET", "/settings")]);
      set({ meta, settings });
      await i18n.changeLanguage(settings.language);
      document.documentElement.lang = settings.language;
      await Promise.all([get().loadRecent(), get().refreshSide()]);
    });
  },

  setSettings: async (patch) => {
    set({ settings: { ...get().settings, ...patch } });
    if (patch.language) {
      await i18n.changeLanguage(patch.language);
      document.documentElement.lang = patch.language;
    }
    await get().guard(() => api("PUT", "/settings", patch));
  },

  loadRecent: async () => {
    const recent = await get().guard(() => api<Recent[]>("GET", "/projects"));
    if (recent) set({ recent });
  },

  openProject: (view) => {
    const first = view.cards.find((c) => c.state !== "approved") ?? view.cards[0];
    set({ project: view, selected: first?.id ?? null });
  },
  closeProject: () => {
    set({ project: null, selected: null });
    void get().loadRecent();
  },

  refreshProject: async () => {
    const id = get().project?.id;
    if (!id) return;
    const view = await get().guard(() => api<ProjectView>("GET", `/projects/${id}`));
    if (view && get().project?.id === id) set({ project: view });
  },

  refreshSide: async () => {
    await get().guard(async () => {
      const [jobs, gpu, modules] = await Promise.all([
        api<Job[]>("GET", "/jobs"), api<Gpu[]>("GET", "/gpu"), api<Modules>("GET", "/modules"),
      ]);
      set({ jobs, gpu, modules });
    });
  },

  select: (selected) => set({ selected }),

  onEvent: (e) => {
    if (e.type === "job") {
      const job: Job = e.job;
      const jobs = [job, ...get().jobs.filter((j) => j.id !== job.id)].sort((a, b) => b.created.localeCompare(a.created));
      set({ jobs });
      const p = get().project;
      if (p && job.project_id === p.id) {
        // keep progress live without refetching the whole project on every tick
        set({ project: { ...p, cards: p.cards.map((c) => (c.id === job.card_id && c.job ? { ...c, job } : c)) } });
      }
    } else if (e.type === "project") {
      if (get().project?.id === e.project_id) void get().refreshProject();
    } else if (e.type === "gpu" || e.type === "settings") {
      void get().refreshSide();
    }
  },
}));

export function errorText(e: { code: string; detail?: string; params?: Record<string, unknown> }): string {
  const key = `errors.${e.code}`;
  return i18n.exists(key) ? i18n.t(key, e.params ?? {}) : i18n.t("errors.unknown");
}

export function text(t: Record<string, string> | undefined, fallback: string): string {
  if (!t) return fallback;
  return t[i18n.language] ?? t.en ?? fallback;
}
