import { useCallback, useEffect, useRef, useState } from "react";
import { ActionIcon, Box, Button, Collapse, Group, Loader, Menu, MultiSelect, Stack, Text, TextInput, Title, UnstyledButton } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconChevronDown, IconChevronRight, IconPlayerPlay } from "@tabler/icons-react";
import { api, type Job, type JobRun, type JobsOverview, type SchedulePreview, type Section } from "../api";
import { duration, OpsTabs, RunStatus, TRIGGER_WORDS, wallClock, when, zoneCity } from "../ui/ops";

const RUN_LABEL: Record<string, string> = {
  build: "Build now",
  sections: "Run sections",
  send: "Send now",
  travel_scan: "Scan now",
  backup: "Back up now",
  export: "Export now",
};

export default function JobsView() {
  const [data, setData] = useState<JobsOverview | null>(null);
  const [runs, setRuns] = useState<JobRun[]>([]);
  const [sections, setSections] = useState<Section[]>([]);
  const timer = useRef<number>();

  const load = useCallback(async () => {
    window.clearTimeout(timer.current);
    try {
      const [o, r] = await Promise.all([api<JobsOverview>("/jobs"), api<{ runs: JobRun[] }>("/jobs/runs?limit=120")]);
      setData(o);
      setRuns(r.runs);
      if (o.jobs.some((j) => j.running)) timer.current = window.setTimeout(load, 2000);
    } catch {
      /* the app asks for the token on 401; other errors leave the last view */
    }
  }, []);
  useEffect(() => {
    load();
    api<{ sections: Section[] }>("/sections").then((r) => setSections(r.sections)).catch(() => {});
    return () => window.clearTimeout(timer.current);
  }, [load]);

  async function run(job: Job, params: Record<string, unknown> = {}) {
    try {
      await api(`/jobs/${job.name}/run`, { method: "POST", body: { ...params, trigger: "ui" } });
      notifications.show({ title: `${job.title}: started`, message: "Its log fills in below." });
    } catch (e) {
      notifications.show({ color: "proof", title: `${job.title} didn't start`, message: String(e).replace(/^Error: /, "") });
    }
    load();
  }

  const travel = data?.travel;
  return (
    <div className="page" style={{ maxWidth: 960 }}>
      <div className="page-head">
        <Title order={1}>Operations</Title>
        <OpsTabs current="jobs" />
        <Text c="dimmed" mt="md" className="measure">
          What the server does on its own and when. Write each schedule in plain words, like “weekdays 6:30” or “sun 18:00”.
        </Text>
      </div>

      <div className="leaf">
        {!data ? <Loader /> : data.jobs.map((job) => (
          <section key={job.name} className="group">
            <div>
              <h2 className="group-title">{job.title}</h2>
              <p className="group-note">{job.description}</p>
            </div>
            <Stack gap="md">
              <JobHead job={job} onRun={run} sections={sections} />
              {job.schedulable && (
                <ScheduleField job={job} travelNote={job.name === "build" && travel?.away
                  ? `Today you're ${travel.place ? `in ${travel.place}` : "away"}, so times are ${zoneCity(travel.effective_timezone)} time.` : ""}
                  onSaved={load} />
              )}
              <RecentRuns runs={runs.filter((r) => r.job === job.name).slice(0, 5)} />
            </Stack>
          </section>
        ))}
      </div>
    </div>
  );
}

function JobHead({ job, onRun, sections }: { job: Job; onRun: (j: Job, p?: Record<string, unknown>) => void; sections: Section[] }) {
  const [only, setOnly] = useState<string[]>([]);
  const last = job.last_run;
  const busy = !!job.running;
  return (
    <Stack gap="sm">
      <Group justify="space-between" gap="sm" wrap="wrap">
        <Text size="sm" c="dimmed">
          {job.running ? <Group gap={8} component="span"><RunStatus status="running" /><span>since {when(job.running.started)}</span></Group>
            : last ? <Group gap={8} component="span" wrap="wrap"><RunStatus status={last.status} /><span className="tnum">{when(last.started_at)}</span></Group>
            : "Hasn't run yet."}
        </Text>
        {job.name === "build" ? (
          <Group gap={0} wrap="nowrap">
            <Button variant="default" leftSection={busy ? <Loader size={14} /> : <IconPlayerPlay size={15} />} disabled={busy}
                    style={{ borderTopRightRadius: 0, borderBottomRightRadius: 0 }} onClick={() => onRun(job)}>
              {busy ? "Running" : RUN_LABEL.build}
            </Button>
            <Menu position="bottom-end">
              <Menu.Target>
                <ActionIcon variant="default" size={36} disabled={busy} aria-label="More ways to build"
                            style={{ borderTopLeftRadius: 0, borderBottomLeftRadius: 0, borderLeft: 0 }}>
                  <IconChevronDown size={15} />
                </ActionIcon>
              </Menu.Target>
              <Menu.Dropdown>
                <Menu.Item onClick={() => onRun(job, { send: true })}>Build and send to Kindle</Menu.Item>
                <Menu.Item onClick={() => onRun(job, { fresh: true })}>Build fresh (rewrite every AI section)</Menu.Item>
              </Menu.Dropdown>
            </Menu>
          </Group>
        ) : job.name === "sections" ? null : (
          <Button variant="default" leftSection={busy ? <Loader size={14} /> : <IconPlayerPlay size={15} />} disabled={busy} onClick={() => onRun(job)}>
            {busy ? "Running" : RUN_LABEL[job.name] ?? "Run now"}
          </Button>
        )}
      </Group>
      {job.name === "sections" && (
        <Group align="flex-end" gap="sm" wrap="wrap">
          <MultiSelect label="Sections to run" placeholder={only.length ? "" : "Pick one or more"} searchable style={{ flex: "1 1 240px" }}
                       data={sections.map((s) => ({ value: s.slug, label: s.meta.title || s.slug }))} value={only} onChange={setOnly} />
          <Button variant="default" disabled={busy || !only.length} onClick={() => onRun(job, { only: only.join(",") })}>Run</Button>
          <Button variant="subtle" color="pencil" disabled={busy || !only.length} onClick={() => onRun(job, { only: only.join(","), fresh: true })}>Run fresh</Button>
        </Group>
      )}
    </Stack>
  );
}

function ScheduleField({ job, travelNote, onSaved }: { job: Job; travelNote: string; onSaved: () => void }) {
  const [text, setText] = useState(job.schedule ?? "");
  const [saved, setSaved] = useState(job.schedule ?? "");
  const [preview, setPreview] = useState<SchedulePreview | null>(null);
  const [error, setError] = useState(job.schedule_error ?? "");
  const [state, setState] = useState<"" | "saving" | "saved">("");

  // Preview as you type (no LLM: schedule.py parses it), then save once it reads well.
  useEffect(() => {
    let live = true;
    const t = window.setTimeout(async () => {
      try {
        const p = await api<SchedulePreview>("/jobs/schedule/preview", { method: "POST", body: { job: job.name, schedule: text || "off", count: 4 } });
        if (!live) return;
        setPreview(p);
        setError("");
        if ((text.trim() || "off") !== (saved.trim() || "off")) {
          setState("saving");
          await api(`/jobs/${job.name}/schedule`, { method: "PUT", body: { schedule: text.trim() || "off" } });
          if (!live) return;
          setSaved(text);
          setState("saved");
          onSaved();
        }
      } catch (e) {
        if (!live) return;
        setPreview(null);
        setState("");
        setError(String(e).replace(/^Error: /, ""));
      }
    }, 450);
    return () => {
      live = false;
      window.clearTimeout(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text, job.name]);

  const away = (preview?.runs ?? []).filter((r) => r.timezone !== preview?.home_timezone || r.departure);
  return (
    <Stack gap={8}>
      <TextInput label="Schedule" value={text} placeholder="off" onChange={(e) => setText(e.currentTarget.value)}
                 error={error ? `${error} Until it reads well, the schedule stays as it was.` : undefined} aria-describedby={`sched-${job.name}`}
                 rightSection={state === "saving" ? <Loader size={14} /> : undefined} />
      {preview && !error && (
        <Box id={`sched-${job.name}`}>
          {preview.off ? (
            <Text size="sm" c="dimmed">Off: runs only when you start it.</Text>
          ) : (
            <Stack gap={4}>
              <Text size="sm">{preview.description}. {state === "saved" ? <Text span c="dimmed" size="sm">Saved.</Text> : null}</Text>
              <Text size="sm" c="dimmed" mt={2}>Next runs</Text>
              <Stack gap={0} component="ul" style={{ listStyle: "none", margin: 0, padding: 0 }}>
                {(preview.runs ?? []).map((r) => (
                  <Text key={r.at} component="li" size="sm" className="tnum">
                    {wallClock(r.at)}
                    {r.timezone !== preview.home_timezone && <Text span size="sm" c="dimmed">, {r.place || zoneCity(r.timezone)} time</Text>}
                    {r.departure && <Text span size="sm" c="dimmed">, before a {wallClock(r.departure).split(" at ")[1]} flight</Text>}
                  </Text>
                ))}
              </Stack>
            </Stack>
          )}
          {preview.follows_itinerary && !preview.off && (
            <Text size="xs" c="dimmed" mt={8} className="measure">
              {away.length ? "These follow your itinerary: " : "Follows your itinerary: "}times are local to wherever you wake
              up, and on a day you fly the build runs at least 90 minutes before departure.
              {travelNote ? ` ${travelNote}` : ""}
            </Text>
          )}
        </Box>
      )}
    </Stack>
  );
}

function RecentRuns({ runs }: { runs: JobRun[] }) {
  const [open, setOpen] = useState<number | null>(null);
  if (!runs.length) return null;
  return (
    <Stack gap={2}>
      <Text size="sm" fw={500} mb={2}>Recent runs</Text>
      {runs.map((r) => {
        const isOpen = open === r.id;
        return (
          <div key={r.id} className="run">
            <UnstyledButton className="run-row" onClick={() => setOpen(isOpen ? null : r.id)} aria-expanded={isOpen}>
              {isOpen ? <IconChevronDown size={14} className="run-chev" /> : <IconChevronRight size={14} className="run-chev" />}
              <RunStatus status={r.status} />
              <Text size="sm" className="tnum">{when(r.started_at)}</Text>
              <Text size="sm" c="dimmed" className="run-trigger">{TRIGGER_WORDS[r.trigger] ?? r.trigger}</Text>
              <Text size="sm" c="dimmed" className="tnum run-dur">{duration(r.started_at, r.finished_at)}</Text>
            </UnstyledButton>
            {r.error && <Text size="sm" c="proof" className="run-error">{r.error}</Text>}
            <Collapse in={isOpen}>
              <pre className="well run-log">{r.log_tail || "No log."}</pre>
            </Collapse>
          </div>
        );
      })}
    </Stack>
  );
}
