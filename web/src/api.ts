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
  enabled?: boolean;
};
export type Section = { slug: string; meta: SectionMeta; prompt: string; options: Config; options_yaml: string };
export type GeneratorInfo = {
  name: string;
  description: string;
  default_options_yaml: string;
  schema: FieldSpec[];
};
export type PaperPage = { id: string; title: string; model?: string };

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
};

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
  date: string;
  headline: string;
  dek: string;
  generated_at: string;
  cards: number;
  notes: string[];
};

export type ToolInfo = { name: string; description: string };
export type ServerTest = { ok: boolean; error?: string; tools: ToolInfo[] };

export class AuthError extends Error {}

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

export async function api<T>(path: string, opts: { method?: string; body?: unknown } = {}): Promise<T> {
  const token = getToken() || memoryToken;
  const res = await fetch(`/api${path}`, {
    method: opts.method || "GET",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 401) throw new AuthError("unauthorized");
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data as T;
}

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
