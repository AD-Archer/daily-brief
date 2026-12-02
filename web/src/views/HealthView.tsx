import { useEffect, useState } from "react";
import { Anchor, Box, Group, Loader, SegmentedControl, Stack, Text, Title } from "@mantine/core";
import { api, type HealthReport, type SectionHealth } from "../api";
import { OpsTabs, SECTION_STATUS } from "../ui/ops";

const ORDER = ["ok", "reused", "empty", "skipped", "failed"];

function counts(s: SectionHealth): string {
  return ORDER.filter((k) => s.statuses[k]).map((k) => `${s.statuses[k]} ${SECTION_STATUS[k][0].toLowerCase()}`).join(", ");
}

const day = (d: string) => new Date(d + "T12:00").toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });

export default function HealthView() {
  const [days, setDays] = useState("7");
  const [data, setData] = useState<HealthReport | null>(null);
  useEffect(() => {
    setData(null);
    api<HealthReport>(`/health/sections?days=${days}`).then(setData).catch(() => {});
  }, [days]);

  return (
    <div className="page" style={{ maxWidth: 960 }}>
      <div className="page-head">
        <Title order={1}>Operations</Title>
        <OpsTabs current="health" />
        <Group justify="space-between" align="flex-end" mt="md" gap="md">
          <Text c="dimmed" className="measure">
            What each section did in recent builds, and which source let it down when it didn't print.
          </Text>
          <SegmentedControl size="xs" value={days} onChange={setDays}
                            data={[{ value: "1", label: "Today" }, { value: "7", label: "7 days" }, { value: "30", label: "30 days" }]} />
        </Group>
      </div>

      <div className="leaf leaf-pad">
        {!data ? <Loader /> : (
          <Stack gap="lg">
            <Text size="sm" c="dimmed">
              {data.builds ? `${data.builds} build${data.builds === 1 ? "" : "s"} since ${day(data.since)}.` : `No builds since ${day(data.since)}.`}
            </Text>
            {data.problems.length > 0 && (
              <div className="draft-note" role="status">
                <Text fw={600} mb={6}>Worth a look</Text>
                <Stack gap={4}>{data.problems.map((p) => <Text key={p} size="sm">{p}</Text>)}</Stack>
              </div>
            )}
            {data.sections.length > 0 && (
              <div role="table" aria-label="Section health" className="htable">
                <div className="hrow hrow-head" role="row">
                  <span>Section</span><span>Last build</span><span>Cards</span><span>Time</span><span>Model</span>
                </div>
                {data.sections.map((s) => <HealthRow key={s.slug} s={s} />)}
              </div>
            )}
          </Stack>
        )}
      </div>
    </div>
  );
}

function HealthRow({ s }: { s: SectionHealth }) {
  const [words, tone] = SECTION_STATUS[s.last.status] ?? [s.last.status, ""];
  const faults = Object.entries(s.sources_at_fault);
  const lastFail = s.failures[s.failures.length - 1];
  return (
    <div className="hrow" role="row">
      <Box className="hrow-wide" style={{ minWidth: 0 }}>
        <Anchor href={`#paper:${encodeURIComponent(s.slug)}`} c="inherit" fw={600}>{s.title}</Anchor>
        <Text size="xs" c="dimmed">{s.kind === "generator" ? "No AI" : "AI"}: {counts(s)}</Text>
      </Box>
      <Group gap={7} wrap="nowrap">
        <span className="dot" data-tone={tone || undefined} />
        <Text size="sm" c={tone === "bad" ? "proof" : undefined}>{words}</Text>
      </Group>
      <Text size="sm" className="tnum">{s.avg_cards ?? "-"}<Text span size="xs" c="dimmed"> avg</Text></Text>
      <Text size="sm" className="tnum">{s.avg_seconds !== null ? `${Math.round(s.avg_seconds)}s` : "-"}</Text>
      <Box className="hrow-wide" style={{ minWidth: 0 }}>
        {s.last.model && <Text size="xs" c="dimmed" ff="monospace" truncate>{s.last.model}</Text>}
        {s.tokens ? <Text size="xs" c="dimmed" className="tnum">{s.tokens.toLocaleString()} tokens</Text> : null}
      </Box>
      {(lastFail || s.tool_errors.length > 0 || faults.length > 0 || s.slow_runs > 0 || s.last.reason) && (
        <Stack gap={2} className="hrow-detail">
          {s.last.reason && s.last.status !== "failed" && <Text size="xs" c="dimmed">{s.last.reason}</Text>}
          {lastFail && <Text size="xs" c="proof">{day(lastFail.date)}: {lastFail.reason}</Text>}
          {s.tool_errors.slice(-2).map((e, i) => (
            <Text key={i} size="xs" c="proof"><Text span ff="monospace" size="xs">{e.tool}</Text>: {e.error}</Text>
          ))}
          {faults.length > 0 && <Text size="xs" c="dimmed">Source at fault: {faults.map(([k, n]) => `${k} (${n})`).join(", ")}</Text>}
          {s.slow_runs > 0 && <Text size="xs" c="dimmed">Slow in {s.slow_runs} run{s.slow_runs === 1 ? "" : "s"}, up to {Math.round(s.max_seconds ?? 0)}s.</Text>}
        </Stack>
      )}
    </div>
  );
}
