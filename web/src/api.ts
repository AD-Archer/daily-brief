export type EnvInfo = {
  set: boolean;
  secret: boolean;
  value: string;
  hint: string;
  default: string | null;
  source: string;
};

// The raw config.yaml tree. Kept loose on purpose: the YAML is the schema.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Config = Record<string, any>;

export type Settings = {
  config: Config;
  env: Record<string, EnvInfo>;
  admin_token_set: boolean;
  version: string;
  roles?: Record<string, string>;
};

export type SectionMeta = {
  title?: string;
  page?: string;
  generator?: string;
  instructions?: string;
  model?: string;
  max_images?: number;
  order?: number;
  servers?: string[] | "all";
  tools?: string[];
  max_cards?: number;
  max_steps?: number;
  weekdays?: string[];
  days?: string | string[];
  when?: Config;
  reuse_if_unchanged?: boolean;
  reuse_ignore?: string[];
  enabled?: boolean;
};
export type Section = { slug: string; meta: SectionMeta; prompt: string; options: Config; options_yaml: string };
export type GeneratorInfo = {
  name: string;
  description: string;
  default_options_yaml: string;
  schema: FieldSpec[];
};
export type PaperPage = { id: string; title: string; model?: string; days?: string | string[]; lead_on?: string | string[] };

/** One generator option field (from the generator's OPTIONS_SCHEMA). */
export type FieldSpec = {
  key: string;
  label: string;
  type: "text" | "number" | "bool" | "select" | "tags" | "list" | "places" | "teams" | "server" | "date";
  help?: string;
  min?: number;
  max?: number;
  choices?: [string, string][];
  fields?: FieldSpec[];
  add_label?: string;
  wide?: boolean;
  /** In a list row: 2 puts the field on a second line under the others (longer per-row settings). */
  line?: 1 | 2;
};

export type ResearchTask = {
  id: number;
  title: string;
  program: string;
  goal: string;
  location: string;
  servers: string[];
  leads_per_run: number;
  max_steps: number;
  enabled: boolean;
  leads: number;
  new_leads: number;
  last_run_at: string | null;
  last_result: string;
};

export type ResearchLead = {
  id: number;
  task_id: number;
  name: string;
  kind: string;
  url: string;
  location: string;
  contact_name: string;
  email: string;
  phone: string;
  why: string;
  next_step: string;
  sources: string[];
  status: string;
  notes: string;
  found_at: string;
};

export type ResearchState = { tasks: ResearchTask[]; leads: ResearchLead[]; statuses: Record<string, string>; schedule: string };

export type Stay = {
  id: string;
  place: string;
  from: string;
  to: string;
  source?: string;
  status: "detected" | "confirmed" | "edited" | "dismissed";
  note?: string;
};
export type Itinerary = { stays: Stay[]; last_scan?: string; schedule?: string };

export type ChatStep = { tool: string; args: Record<string, unknown>; ok: boolean; result: string };
export type ChatMessage = { role: "user" | "assistant"; content: string; steps?: ChatStep[]; error?: boolean };
export type Commit = {
  commit: string;
  short: string;
  date: string;
  subject: string;
  body: string;
  files: { status: string; path: string }[];
};
export type ModelTest = {
  ok: boolean;
  model?: string;
  error?: string;
  latency_ms?: number;
  tool_calling?: boolean;
  reply?: string;
  tested_at?: number;
};
export type Catalog = Record<string, ServerTest>;
export type DesignerDraft = {
  edit: string | null;
  section: { slug: string; meta: SectionMeta; prompt: string; options_yaml: string; options?: Config };
  new_page: PaperPage | null;
  explanation: string;
  warnings: string[];
};
export type Idea = { title: string; page: string; why: string; request: string; uses?: string };

/** Shell-style glob (*, ?) like Python's fnmatch. */
export function globMatch(pattern: string, text: string): boolean {
  const re = new RegExp(
    "^" + pattern.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".") + "$",
  );
  return re.test(text);
}

/** Same rule as the server: a pattern matches "server.tool" or just "tool". */
export function toolMatches(server: string, tool: string, patterns: string[]): boolean {
  return patterns.some((p) => globMatch(p, `${server}.${tool}`) || globMatch(p, tool));
}

export function slugify(s: string): string {
  return s
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");
}

export type BuildState = {
  running: boolean;
  log: string[];
  error: string | null;
  started: number | null;
  finished: number | null;
  only: string[] | null;
  date: string | null;
};

export type EditionInfo = {
  id: string; // "2026-12-02", or "2026-12-02-v2" for a later build that day (also the file name)
  date: string;
  version: number;
  headline: string;
  dek: string;
  generated_at: string;
  cards: number;
  notes: string[];
};

export type ToolInfo = { name: string; description: string };
export type ServerTest = { ok: boolean; error?: string; tools: ToolInfo[] };

export class AuthError extends Error {}

/** Fired on window when the API answers 401, so the app can ask for the admin token again. */
export const AUTH_EVENT = "daily-brief:unauthorized";

// Storage keys keep the project's old name so browsers stay signed in.
const TOKEN_KEY = "kindle-update.admin-token";

export function getToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) || "";
  } catch {
    return "";
  }
}

export function setToken(token: string): void {
  try {
    localStorage.setItem(TOKEN_KEY, token);
  } catch {
    /* storage unavailable: token lasts for this page only */
  }
  memoryToken = token;
}

let memoryToken = "";

export function forgetToken(): void {
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* storage unavailable */
  }
  memoryToken = "";
}

export async function api<T>(path: string, opts: { method?: string; body?: unknown; token?: string; quiet401?: boolean } = {}): Promise<T> {
  const token = opts.token ?? (getToken() || memoryToken);
  const res = await fetch(`/api${path}`, {
    method: opts.method || "GET",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 401) {
    if (!opts.quiet401 && opts.token === undefined) window.dispatchEvent(new Event(AUTH_EVENT));
    throw new AuthError("unauthorized");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data as T;
}

/** Download an API file (sent with the admin token) and save it under the server's file name. */
export async function download(path: string): Promise<string> {
  const token = getToken() || memoryToken;
  const res = await fetch(`/api${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (res.status === 401) throw new AuthError("unauthorized");
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const name = res.headers.get("Content-Disposition")?.match(/filename="([^"]+)"/)?.[1] || "paper-export.zip";
  const url = URL.createObjectURL(await res.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  return name;
}

// --- operations: jobs, tokens, backups, health, intake ------------------------------------------------

export type JobRun = {
  id: number;
  job: string;
  trigger: string;
  params: Record<string, unknown>;
  started_at: string;
  finished_at: string | null;
  status: "running" | "ok" | "error" | "interrupted" | string;
  log_tail?: string | null;
  error: string | null;
  result: Record<string, unknown> | null;
};
export type LiveRun = {
  id: number; job: string; trigger: string; params: Record<string, unknown>; started: number; finished: number | null;
  status: string; error: string | null; result: Record<string, unknown> | null; log: string[];
};
export type Job = {
  name: string;
  title: string;
  description: string;
  params: Record<string, string>;
  schedulable: boolean;
  lane: string;
  schedule: string | null;
  schedule_description: string | null;
  schedule_error: string | null;
  next_run: string | null;
  running: LiveRun | null;
  last_run: JobRun | null;
};
export type TravelToday = {
  date: string; effective_timezone: string; home_timezone: string; away: boolean; place: string | null; departures_today: string[];
};
export type JobToken = {
  id: number; name: string; hint: string; jobs: string[] | null; created_at: string; last_used_at: string | null; revoked_at?: string | null;
};
export type JobsOverview = {
  jobs: Job[];
  travel: TravelToday;
  now: string;
  security: { admin_token: "set" | "off" | "missing"; host: string | null; warning: string | null };
  tokens: JobToken[];
};
export type SchedulePreview = {
  ok: boolean;
  error?: string;
  schedule: string;
  description: string;
  off: boolean;
  next_runs: string[];
  runs: { at: string; timezone: string; place: string | null; departure: string | null }[];
  home_timezone: string;
  follows_itinerary: boolean;
};
export type Backup = { name: string; date: string; kind: "daily" | "weekly" | "pre-restore" | "other"; size: number; modified: string };
export type SectionHealth = {
  slug: string;
  title: string;
  kind: string;
  runs: number;
  statuses: Record<string, number>;
  last: { date: string; status: string; reason: string; source: string; cards: number; duration: number; model: string };
  avg_seconds: number | null;
  max_seconds: number | null;
  avg_cards: number | null;
  tokens: number | null;
  slow_runs: number;
  failures: { date: string; reason: string; source: string }[];
  tool_errors: { date: string; tool?: string; error?: string }[];
  sources_at_fault: Record<string, number>;
};
export type HealthReport = { days: number; since: string; builds: number; slow_seconds: number; sections: SectionHealth[]; problems: string[] };
export type Clipping = {
  id: number; url: string; title: string; site: string; note: string; image: string; error: string; status: string;
  added_at: string; delivered_on: string | null; words: number;
};
export type Highlight = {
  id: number; book_title: string; author: string; text: string; note: string; location: string; highlighted_at: string; source: string; created_at: string;
};
export type ControlStatus = {
  title: string;
  access: "admin" | "token";
  jobs: {
    name: string;
    title: string;
    running: { id: number; job: string; started: number; line?: string } | null;
    last: { id: number; status: string; trigger: string; started_at: string; finished_at: string | null; error: string | null; summary: string | null } | null;
  }[];
  edition: { date: string; headline: string | null; files: Partial<Record<"html" | "epub" | "pdf", string>> } | null;
};

/** Immutably set a nested value; `undefined` deletes the key. */
export function setIn<T extends Config>(obj: T, path: string[], value: unknown): T {
  const copy: Config = Array.isArray(obj) ? [...obj] : { ...obj };
  const [head, ...rest] = path;
  if (rest.length === 0) {
    if (value === undefined) delete copy[head];
    else copy[head] = value;
  } else {
    copy[head] = setIn(copy[head] ?? {}, rest, value);
  }
  return copy as T;
}

export function getIn(obj: Config | undefined, path: string[]): unknown {
  return path.reduce<unknown>((o, k) => (o && typeof o === "object" ? (o as Config)[k] : undefined), obj);
}
