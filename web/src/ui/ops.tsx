import { Group, Loader, Text } from "@mantine/core";

/** The places under Operations, shown as a quiet row of pills under the page heading. */
export const OPS_TABS = [
  { id: "jobs", label: "Jobs" },
  { id: "health", label: "Section health" },
  { id: "backups", label: "Backups" },
  { id: "alerts", label: "Alerts" },
  { id: "remote", label: "Remote access" },
] as const;
export type OpsTab = (typeof OPS_TABS)[number]["id"];

export function OpsTabs({ current }: { current: OpsTab }) {
  return (
    <nav className="subnav" aria-label="Operations">
      {OPS_TABS.map((t) => (
        <a key={t.id} href={`#${t.id}`} aria-current={current === t.id ? "page" : undefined}>{t.label}</a>
      ))}
    </nav>
  );
}

const RUN_WORDS: Record<string, [string, string]> = {
  ok: ["Done", "ok"],
  error: ["Failed", "bad"],
  interrupted: ["Interrupted", "bad"],
  running: ["Running", ""],
};

/** A job run's status as a dot and plain words. */
export function RunStatus({ status, size = "sm" }: { status: string; size?: "xs" | "sm" | "md" }) {
  const [words, tone] = RUN_WORDS[status] ?? [status, ""];
  return (
    <Group gap={7} wrap="nowrap" component="span">
      {status === "running" ? <Loader size={10} /> : <span className="dot" data-tone={tone || undefined} />}
      <Text span size={size} c={tone === "bad" ? "proof" : undefined}>{words}</Text>
    </Group>
  );
}

/** How a section's status in a build reads (health.py), and its dot. */
export const SECTION_STATUS: Record<string, [string, string]> = {
  ok: ["Printed", "ok"],
  reused: ["Reused", "ok"],
  empty: ["Nothing to print", ""],
  skipped: ["Skipped", ""],
  failed: ["Failed", "bad"],
};

export const TRIGGER_WORDS: Record<string, string> = {
  schedule: "On schedule",
  ui: "From the editor",
  api: "Remote link",
  mcp: "From an MCP client",
  cli: "From the command line",
};

const sameDay = (a: Date, b: Date) => a.toDateString() === b.toDateString();

/** "today at 9:55", "yesterday at 3:02", "Mon, Dec 1 at 6:30" in this browser's time. */
export function when(iso: string | number | null | undefined): string {
  if (iso === null || iso === undefined || iso === "") return "";
  const d = typeof iso === "number" ? new Date(iso * 1000) : new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const now = new Date();
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (sameDay(d, now)) return `today at ${time}`;
  if (sameDay(d, yesterday)) return `yesterday at ${time}`;
  return `${d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" })} at ${time}`;
}

/** The wall-clock time an ISO string names, in its own offset (a schedule time where you'll be). */
export function wallClock(iso: string): string {
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/);
  if (!m) return iso;
  const day = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), 12);
  const h = Number(m[4]);
  const t = new Date(2000, 0, 1, h, Number(m[5])).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return `${day.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" })} at ${t}`;
}

export function duration(from: string | number | null | undefined, to: string | number | null | undefined): string {
  if (!from || !to) return "";
  const a = typeof from === "number" ? from * 1000 : new Date(from).getTime();
  const b = typeof to === "number" ? to * 1000 : new Date(to).getTime();
  const s = Math.max(0, Math.round((b - a) / 1000));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  return m < 60 ? `${m}m ${s % 60}s` : `${Math.floor(m / 60)}h ${m % 60}m`;
}

export function bytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** "Europe/Dublin" -> "Dublin". */
export function zoneCity(tz: string): string {
  return (tz.split("/").pop() || tz).replace(/_/g, " ");
}
