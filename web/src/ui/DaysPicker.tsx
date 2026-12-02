import { Chip, Group, Input, SegmentedControl, Stack } from "@mantine/core";

export const WEEKDAYS: [string, string][] = [["mon", "Mon"], ["tue", "Tue"], ["wed", "Wed"], ["thu", "Thu"], ["fri", "Fri"], ["sat", "Sat"], ["sun", "Sun"]];

type Days = string | string[] | undefined;
type Mode = "all" | "weekdays" | "weekends" | "some";

/** Normalise a `days:` value (see conditions.py) to a mode and the picked days. */
export function readDays(v: Days): { mode: Mode; picked: string[] } {
  if (v === undefined || v === null || v === "" || v === "daily" || (Array.isArray(v) && v.length === 0)) return { mode: "all", picked: [] };
  const list = (Array.isArray(v) ? v : String(v).split(/[,\s]+/)).map((d) => String(d).trim().toLowerCase()).filter(Boolean);
  if (list.length === 1 && /^weekdays?$/.test(list[0])) return { mode: "weekdays", picked: [] };
  if (list.length === 1 && /^weekends?$/.test(list[0])) return { mode: "weekends", picked: [] };
  const picked = new Set<string>();
  for (const d of list) {
    if (/^weekdays?$/.test(d)) ["mon", "tue", "wed", "thu", "fri"].forEach((x) => picked.add(x));
    else if (/^weekends?$/.test(d)) ["sat", "sun"].forEach((x) => picked.add(x));
    else picked.add(d.slice(0, 3));
  }
  return { mode: "some", picked: WEEKDAYS.map(([k]) => k).filter((k) => picked.has(k)) };
}

/** "Every day" | "Weekdays" | "Weekends" | "Some days" + day chips. `allLabel` names the empty choice. */
export function DaysPicker({ label, description, value, onChange, allLabel = "Daily" }: {
  label: string;
  description?: string;
  value: Days;
  onChange: (v: Days) => void;
  allLabel?: string;
}) {
  const { mode, picked } = readDays(value);
  const setMode = (m: string) => onChange(m === "all" ? undefined : m === "some" ? (picked.length ? picked : ["mon"]) : m);
  return (
    <Input.Wrapper label={label} description={description}>
      <Stack gap={8} mt={4}>
        <SegmentedControl size="sm" value={mode} onChange={setMode} w="fit-content" style={{ maxWidth: "100%" }}
          data={[{ value: "all", label: allLabel }, { value: "weekdays", label: "Weekdays" }, { value: "weekends", label: "Weekends" }, { value: "some", label: "Some days" }]} />
        {mode === "some" && (
          <Chip.Group multiple value={picked} onChange={(v) => onChange(v.length ? WEEKDAYS.map(([k]) => k).filter((k) => v.includes(k)) : undefined)}>
            <Group gap={6}>{WEEKDAYS.map(([v, l]) => <Chip key={v} value={v} size="sm" variant="light">{l}</Chip>)}</Group>
          </Chip.Group>
        )}
      </Stack>
    </Input.Wrapper>
  );
}

/** A short phrase for a `days:` value, e.g. "weekends" or "Mon, Wed". */
export function describeDays(v: Days): string {
  const { mode, picked } = readDays(v);
  if (mode === "all") return "every day";
  if (mode !== "some") return mode;
  return picked.map((d) => d[0].toUpperCase() + d.slice(1)).join(", ");
}
