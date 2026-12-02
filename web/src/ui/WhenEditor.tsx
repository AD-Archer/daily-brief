import { useEffect, useState } from "react";
import yaml from "js-yaml";
import { Anchor, Checkbox, Chip, Group, MultiSelect, NumberInput, Stack, TagsInput, Text, Textarea } from "@mantine/core";
import type { Config } from "../api";
import { WEEKDAYS, describeDays } from "./DaysPicker";

const SIMPLE = ["trip_within_days", "meeting_today", "weekday", "day_of_month"];
const MONTH_DAYS = [...Array.from({ length: 31 }, (_, i) => ({ value: String(i + 1), label: String(i + 1) })), { value: "-1", label: "Last day" }];

/** Whether a `when:` mapping fits the form (else it is edited as YAML). */
function isSimple(w: Config | undefined): boolean {
  if (!w) return true;
  return Object.keys(w).every((k) => SIMPLE.includes(k))
    && (typeof w.meeting_today !== "object" || w.meeting_today === null || Object.keys(w.meeting_today).every((k) => k === "exclude" || k === "server" || k === "calendars" || k === "skip_calendars"));
}

const asList = (v: unknown): string[] => (Array.isArray(v) ? v.map(String) : v === undefined || v === null || v === "" ? [] : String(v).split(/[,\s]+/).filter(Boolean));

/** "a trip within 7 days and a meeting today", for the collapsed summary. */
export function describeWhen(w: Config | undefined): string {
  if (!w || !Object.keys(w).length) return "";
  if (!isSimple(w)) return "a custom condition";
  const parts: string[] = [];
  if (w.trip_within_days !== undefined) parts.push(`a trip within ${w.trip_within_days} days`);
  if (w.meeting_today) parts.push("a meeting today");
  if (w.weekday !== undefined) parts.push(`on ${describeDays(w.weekday)}`);
  if (w.day_of_month !== undefined) parts.push(`on day ${asList(w.day_of_month).map((d) => (d === "-1" ? "last" : d)).join(", ")} of the month`);
  return parts.join(" and ");
}

/** The form for a section's `when:` conditions (conditions.py), with raw YAML for any/all/not. */
export function WhenEditor({ value, onChange }: { value: Config | undefined; onChange: (v: Config | undefined) => void }) {
  const simple = isSimple(value);
  const [raw, setRaw] = useState(!simple);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    if (!simple) setRaw(true);
  }, [simple]);
  useEffect(() => {
    if (raw) setText(value && Object.keys(value).length ? yaml.dump(value) : "");
    // Only when switching to YAML: typing must not be overwritten.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [raw]);

  const w = value ?? {};
  const set = (k: string, v: unknown) => {
    const next: Config = { ...w };
    if (v === undefined) delete next[k];
    else next[k] = v;
    onChange(Object.keys(next).length ? next : undefined);
  };
  const meeting = w.meeting_today;
  const exclude = typeof meeting === "object" && meeting ? asList(meeting.exclude) : [];

  if (raw) {
    return (
      <Stack gap="xs">
        <Textarea label="Conditions as YAML" autosize minRows={4} ff="monospace" value={text} error={error || undefined}
                  description="Keys: trip_within_days, meeting_today, weekday, day_of_month, and any / all / not to combine them."
                  styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)", fontSize: 13 } }}
                  onChange={(e) => {
                    const t = e.currentTarget.value;
                    setText(t);
                    try {
                      const parsed = t.trim() ? yaml.load(t) : undefined;
                      if (parsed !== undefined && (typeof parsed !== "object" || parsed === null || Array.isArray(parsed))) throw new Error("Write it as keys and values, like trip_within_days: 7");
                      setError("");
                      onChange(parsed as Config | undefined);
                    } catch (err) {
                      setError(String((err as Error).message || err).split("\n")[0]);
                    }
                  }} />
        {isSimple(value) && <Anchor component="button" type="button" size="sm" w="fit-content" onClick={() => setRaw(false)}>Use the form</Anchor>}
      </Stack>
    );
  }

  return (
    <Stack gap="md">
      <Text size="sm" c="dimmed">Checked before the section runs, so a day it isn't needed costs nothing. When several are ticked, all must hold.</Text>
      <Group gap="sm" align="center" wrap="wrap">
        <Checkbox label="A trip is coming up, within" checked={w.trip_within_days !== undefined}
                  onChange={(e) => set("trip_within_days", e.currentTarget.checked ? 7 : undefined)} />
        <Group gap="xs" wrap="nowrap"><NumberInput w={80} size="xs" min={0} max={60} aria-label="Days ahead" disabled={w.trip_within_days === undefined}
                     value={w.trip_within_days ?? 7} onChange={(v) => set("trip_within_days", v === "" ? 7 : Number(v))} />
        <Text size="sm">days</Text></Group>
      </Group>
      <Stack gap={8}>
        <Checkbox label="There's a meeting on today's calendar" checked={!!meeting}
                  onChange={(e) => set("meeting_today", e.currentTarget.checked ? true : undefined)} />
        {!!meeting && (
          <TagsInput ml={30} size="sm" label="Not counting meetings named" placeholder={exclude.length ? "" : "office hours, lunch"}
                     description="Any part of the title, not case-sensitive. All-day, declined, free and focus time never count."
                     value={exclude}
                     onChange={(v) => {
                       const rest: Config = { ...(typeof meeting === "object" ? meeting : {}) };
                       if (v.length) rest.exclude = v;
                       else delete rest.exclude;
                       set("meeting_today", Object.keys(rest).length ? rest : true);
                     }} />
        )}
      </Stack>
      <Stack gap={8}>
        <Checkbox label="On certain days of the week" checked={w.weekday !== undefined}
                  onChange={(e) => set("weekday", e.currentTarget.checked ? ["sat", "sun"] : undefined)} />
        {w.weekday !== undefined && (
          <Chip.Group multiple value={asList(w.weekday).map((d) => d.slice(0, 3).toLowerCase())}
                      onChange={(v) => set("weekday", v.length ? WEEKDAYS.map(([k]) => k).filter((k) => v.includes(k)) : undefined)}>
            <Group gap={6} ml={30}>{WEEKDAYS.map(([v, l]) => <Chip key={v} value={v} size="sm" variant="light">{l}</Chip>)}</Group>
          </Chip.Group>
        )}
      </Stack>
      <Stack gap={8}>
        <Checkbox label="On certain days of the month" checked={w.day_of_month !== undefined}
                  onChange={(e) => set("day_of_month", e.currentTarget.checked ? [1] : undefined)} />
        {w.day_of_month !== undefined && (
          <MultiSelect ml={30} size="sm" aria-label="Days of the month" data={MONTH_DAYS} searchable maw={360}
                       value={asList(w.day_of_month)}
                       onChange={(v) => set("day_of_month", v.length ? v.map(Number) : undefined)} />
        )}
      </Stack>
      <Anchor component="button" type="button" size="sm" w="fit-content" onClick={() => setRaw(true)}>Write it as YAML (for any, all and not)</Anchor>
    </Stack>
  );
}
