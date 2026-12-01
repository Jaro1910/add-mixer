export type CardState = "locked" | "ready" | "review" | "approved" | "stale";
export type Text = Record<string, string>;

export interface ErrorInfo { code: string; detail: string; params: Record<string, unknown>; at?: string }

export interface Job {
  id: string; kind: "card" | "test" | "install"; role: string; module_id: string; project_id: string | null;
  card_id: string | null; item_id: string | null; state: "queued" | "running" | "done" | "failed" | "cancelled";
  progress: number; message: string; error: ErrorInfo | null; device: string | null; created: string;
  finished: string | null; cancel_requested: boolean;
}

export interface Card {
  id: string; title: Text; kind: "input" | "job" | "task" | "editor" | "export"; task: string | null; role: string | null; requires: string[];
  foreach: { card: string; path: string | null } | null;
  fields: { id: string; type: "text" | "textarea" | "select" | "multiselect" | "sources"; label: Text; options_from: string | null; default: unknown; required: boolean }[];
  state: CardState; runnable: boolean; can_approve: boolean; usable: number | null; current_fresh: boolean;
  blocked_by: string[]; current: number | null; approved: number | null; versions: number[];
  last_error: ErrorInfo | null; job: Job | null; module: string | null; needs_module: boolean;
}

export interface ProjectView {
  id: string; name: string; path: string; created: string; modified: string;
  flow: { id: string; name: Text }; cards: Card[];
  settings: { theme?: { colors: Record<string, string> } };
}

export interface FileRef { path: string; name: string; kind: string }
export interface Item { id: string; data: unknown; files: FileRef[]; meta: Record<string, any> }
export interface Version {
  n: number; created: string; origin: "run" | "regenerate" | "manual" | "edit"; regenerated_item: string | null;
  inputs: Record<string, number>; params: Record<string, unknown>; items: Item[]; fresh: boolean;
}

export interface Recent { id: string; name: string; path: string; opened: string; exists: boolean }
export interface Meta { version: string; roles: string[]; default_projects_dir: string }
export interface Settings { language: string; ui_mode: "simple" | "advanced"; storage_dir?: string | null }
export interface Gpu {
  position: number; index: number | null; name: string; total_mb: number; reserved_mb: number;
  real_used_mb: number | null; loaded: { module: string; vram_mb: number }[]; busy_with: string | null; waiting: number;
}
export interface License { name: string; url: string | null; file: string | null; commercial_use: boolean | null; note?: Record<string, string> }
export interface ModuleRow {
  id: string; name: string; version: string; roles: string[]; vram_mb: number; vram_parts_mb: number[]; has_test: boolean;
  running: boolean; needs_install: boolean; installed: boolean; endpoint: string | null; endpoint_kind: string; endpoint_model: string | null; gpus: number[] | null; gpu_choice: boolean; capabilities: Record<string, unknown>;
  license: License | null; install: { weights_source: string | null; weights_dir: string | null; installed_at: string } | null;
}
export interface InstallPlan {
  module: string; fits_gpu: boolean; vram_parts_mb: number[]; disk_needed_mb: number; download_mb: number; disk_free_mb: number;
  storage: string; license: License | null; license_text: string | null; needs_environment: boolean; weights_files: number; installed: boolean;
  questions: { id: string; type: string; label?: Text; default?: string; optional?: boolean }[]; answers: Record<string, string>;
}
export interface SystemScan {
  os: { system: string; release: string; machine: string }; driver: string | null;
  gpus: { index: number; name: string; total_mb: number; used_mb: number }[];
  storage: { path: string; free_mb: number }; programs: { uv: string | null; ffmpeg: string | null };
}
export interface Modules { modules: ModuleRow[]; active: Record<string, string | null>; problems: { path: string; detail: string }[]; profiles: Record<string, Record<string, string>> }

export interface SourceEntry { id: string; kind: "url" | "image" | "video" | "audio" | "pdf" | "srt" | "text"; name: string; path?: string; url?: string; transcribe?: boolean; cutout?: boolean;
  /** a framed photo: `path` is the framed file, `original` the whole photo, `crop` the frame in fractions of its sides */
  original?: string; crop?: { x: number; y: number; w: number; h: number } }
export interface Lists {
  sizes: { id: string; ratio: string | null }[];
  industries: { id: string; name: Text }[];
  tones?: { id: string; name: Text }[];
  languages: { id: string }[];
  voices?: { id: string; name: string }[];
  brand_kits?: { id: string; name: string }[];
}
