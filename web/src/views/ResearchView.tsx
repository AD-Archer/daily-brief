import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ActionIcon, Anchor, Button, Group, Loader, Modal, NumberInput, Select, Stack, Switch, TagsInput, Text, Textarea,
  TextInput, Title, Tooltip,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconDownload, IconPencil, IconPlayerPlay, IconPlus, IconTrash } from "@tabler/icons-react";
import { api, getToken, type ResearchLead, type ResearchState, type ResearchTask } from "../api";

type Draft = Partial<ResearchTask> & { id?: number };

const when = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString(undefined, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "never";

export default function ResearchView() {
  const [data, setData] = useState<ResearchState | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [taskFilter, setTaskFilter] = useState<string | null>("all");
  const [statusFilter, setStatusFilter] = useState<string | null>("open");
  const [running, setRunning] = useState<number | "all" | null>(null);

  const load = useCallback(async () => setData(await api<ResearchState>("/research")), []);
  useEffect(() => {
    load();
  }, [load]);

  async function saveTask(d: Draft) {
    try {
      const body = { ...d, servers: d.servers ?? [] };
      setData(await api<ResearchState>(d.id ? `/research/tasks/${d.id}` : "/research/tasks", { method: d.id ? "PUT" : "POST", body }));
      setDraft(null);
    } catch (e) {
      notifications.show({ color: "proof", title: "Not saved", message: String(e) });
    }
  }
  async function patchTask(t: ResearchTask, p: Partial<ResearchTask>) {
    setData(await api<ResearchState>(`/research/tasks/${t.id}`, { method: "PUT", body: p }));
  }
  async function removeTask(t: ResearchTask) {
    if (!confirm(`Delete “${t.title}” and its ${t.leads} lead${t.leads === 1 ? "" : "s"}?`)) return;
    setData(await api<ResearchState>(`/research/tasks/${t.id}`, { method: "DELETE" }));
  }
  async function run(t?: ResearchTask) {
    setRunning(t ? t.id : "all");
    try {
      await api(`/jobs/research/run`, { method: "POST", body: { ...(t ? { task: String(t.id) } : {}), trigger: "ui" } });
      notifications.show({ title: "Researching", message: `${t ? `“${t.title}”` : "Every task"} is running in the background. New leads show up here; it takes a few minutes per task.` });
    } catch (e) {
      notifications.show({ color: "proof", title: "Not started", message: String(e) });
    } finally {
      setRunning(null);
    }
  }
  async function patchLead(l: ResearchLead, p: Partial<ResearchLead>) {
    try {
      const r = await api<{ lead: ResearchLead }>(`/research/leads/${l.id}`, { method: "PUT", body: p });
      setData((d) => d && { ...d, leads: d.leads.map((x) => (x.id === l.id ? r.lead : x)) });
    } catch (e) {
      notifications.show({ color: "proof", title: "Not saved", message: String(e) });
    }
  }

  const titles = useMemo(() => Object.fromEntries((data?.tasks ?? []).map((t) => [t.id, t.title])), [data]);
  const closed = ["declined", "dismissed"];
  const leads = (data?.leads ?? []).filter((l) =>
    (taskFilter === "all" || String(l.task_id) === taskFilter)
    && (statusFilter === "all" || (statusFilter === "open" ? !closed.includes(l.status) : l.status === statusFilter)));
  const statusData = Object.entries(data?.statuses ?? {}).map(([value, label]) => ({ value, label }));

  return (
    <div className="page" style={{ maxWidth: 1180 }}>
      <Group className="page-head" justify="space-between" align="flex-end" gap="md">
        <div>
          <Title order={1}>Research</Title>
          <Text c="dimmed" mt={6} className="measure">
            Standing tasks the research bot works on {data?.schedule && data.schedule !== "off" ? data.schedule.toLowerCase() : "when you run it"}:
            sponsors, venues, catering, donors. It only keeps leads it found on real pages, never finds the same one twice,
            and new ones print in the paper with a next step.
          </Text>
        </div>
        <Group gap="xs">
          <Button variant="default" leftSection={<IconDownload size={15} />}
                  onClick={async () => {  // the API needs the token header, so fetch it rather than link to it
                    const r = await fetch("/api/research/leads.csv", { headers: { Authorization: `Bearer ${getToken()}` } });
                    const url = URL.createObjectURL(await r.blob());
                    Object.assign(document.createElement("a"), { href: url, download: "leads.csv" }).click();
                    URL.revokeObjectURL(url);
                  }}>Leads as CSV</Button>
          <Button variant="default" leftSection={running === "all" ? <Loader size={14} /> : <IconPlayerPlay size={15} />}
                  disabled={running !== null || !data?.tasks.some((t) => t.enabled)} onClick={() => run()}>Run all now</Button>
          <Button leftSection={<IconPlus size={15} />} onClick={() => setDraft({ leads_per_run: 5, max_steps: 30, enabled: true, servers: [] })}>New task</Button>
        </Group>
      </Group>

      {!data ? <Loader /> : (
        <Stack gap="xl">
          <section aria-label="Tasks">
            <div className="rows">
              <div className="list-head"><span>Tasks</span><span>{data.tasks.length}</span></div>
              {data.tasks.length === 0 && (
                <Text size="sm" c="dimmed" p="md">
                  No tasks yet. Try “Cheap catering for Phantom”: caterers or restaurants in Burlington that donate or discount
                  food for a 40-person teen hackathon.
                </Text>
              )}
              {data.tasks.map((t) => (
                <div key={t.id} className="row research-task" data-off={!t.enabled || undefined}>
                  <div style={{ minWidth: 0 }}>
                    <Text fw={600}>{t.title}</Text>
                    <Text size="sm" c="dimmed" lineClamp={2}>{[t.program, t.location].filter(Boolean).join(" · ")}{t.program || t.location ? ". " : ""}{t.goal}</Text>
                    <Text className="row-meta" mt={4}>
                      {t.new_leads} new of {t.leads} lead{t.leads === 1 ? "" : "s"}, {t.leads_per_run} per run. Last run {when(t.last_run_at)}{t.last_result ? `: ${t.last_result.slice(0, 160)}` : ""}
                    </Text>
                  </div>
                  <Group gap={4} wrap="nowrap">
                    <Tooltip label={t.enabled ? "Runs on schedule" : "Paused"}>
                      <Switch size="sm" checked={t.enabled} aria-label={`${t.enabled ? "Pause" : "Resume"} ${t.title}`} onChange={(e) => patchTask(t, { enabled: e.currentTarget.checked })} />
                    </Tooltip>
                    <Tooltip label="Run now"><ActionIcon variant="subtle" aria-label={`Run ${t.title} now`} disabled={running !== null} onClick={() => run(t)}>
                      {running === t.id ? <Loader size={14} /> : <IconPlayerPlay size={16} />}</ActionIcon></Tooltip>
                    <Tooltip label="Edit"><ActionIcon variant="subtle" color="pencil" aria-label={`Edit ${t.title}`} onClick={() => setDraft(t)}><IconPencil size={16} /></ActionIcon></Tooltip>
                    <Tooltip label="Delete"><ActionIcon variant="subtle" color="pencil" aria-label={`Delete ${t.title}`} onClick={() => removeTask(t)}><IconTrash size={16} /></ActionIcon></Tooltip>
                  </Group>
                </div>
              ))}
            </div>
          </section>

          <section aria-label="Leads">
            <Group justify="space-between" mb="sm" gap="sm">
              <Title order={2} size="h3">Leads</Title>
              <Group gap="xs">
                <Select size="sm" w={220} aria-label="Task" allowDeselect={false} value={taskFilter} onChange={setTaskFilter}
                        data={[{ value: "all", label: "Every task" }, ...data.tasks.map((t) => ({ value: String(t.id), label: t.title }))]} />
                <Select size="sm" w={170} aria-label="Status" allowDeselect={false} value={statusFilter} onChange={setStatusFilter}
                        data={[{ value: "open", label: "Still open" }, { value: "all", label: "Every status" }, ...statusData]} />
              </Group>
            </Group>
            <div className="rows">
              {leads.length === 0 && <Text size="sm" c="dimmed" p="md">No leads here yet.</Text>}
              {leads.map((l) => (
                <div key={l.id} className={`lead${l.status === "new" ? " needs-review" : ""}`}>
                  <div style={{ minWidth: 0 }}>
                    <Group gap={8} wrap="nowrap" align="baseline">
                      {l.url ? <Anchor href={l.url} target="_blank" rel="noreferrer" fw={600}>{l.name}</Anchor> : <Text fw={600}>{l.name}</Text>}
                      {l.kind && <Text size="xs" c="dimmed">{l.kind}</Text>}
                    </Group>
                    <Text size="sm" mt={2}>{l.why}</Text>
                    {l.next_step && <Text size="sm" mt={4}><b>Next:</b> {l.next_step}</Text>}
                    <Text className="row-meta" mt={4}>
                      {[titles[l.task_id], l.contact_name, l.email, l.phone, l.location, `found ${when(l.found_at)}`].filter(Boolean).join(" · ")}
                    </Text>
                    <Text className="row-meta">Sources: {l.sources.map((s, i) => (
                      <span key={s}>{i ? ", " : ""}<Anchor href={s} target="_blank" rel="noreferrer" size="xs" c="dimmed">{s.replace(/^https?:\/\/(www\.)?/, "").slice(0, 60)}</Anchor></span>
                    ))}</Text>
                  </div>
                  <Stack gap={6} className="lead-side">
                    <Select size="sm" aria-label={`Status of ${l.name}`} allowDeselect={false} data={statusData} value={l.status} onChange={(v) => v && patchLead(l, { status: v })} />
                    <TextInput size="sm" placeholder="Notes" aria-label={`Notes on ${l.name}`} defaultValue={l.notes}
                               onBlur={(e) => e.currentTarget.value !== l.notes && patchLead(l, { notes: e.currentTarget.value })} />
                  </Stack>
                </div>
              ))}
            </div>
          </section>
        </Stack>
      )}

      <Modal opened={!!draft} onClose={() => setDraft(null)} title={draft?.id ? "Edit research task" : "New research task"} size="lg">
        {draft && (
          <Stack gap="sm">
            <TextInput label="Title" placeholder="Cheap catering for Phantom" value={draft.title ?? ""} onChange={(e) => setDraft({ ...draft, title: e.currentTarget.value })} data-autofocus />
            <Textarea label="What you need" autosize minRows={3}
                      description="Be specific: who, what, how many, when, and what a good lead looks like."
                      placeholder="Caterers or restaurants that donate or discount food for a 40-person teen hackathon on Feb 3. Vegetarian options matter."
                      value={draft.goal ?? ""} onChange={(e) => setDraft({ ...draft, goal: e.currentTarget.value })} />
            <Group grow>
              <TextInput label="Program" placeholder="Phantom" value={draft.program ?? ""} onChange={(e) => setDraft({ ...draft, program: e.currentTarget.value })} />
              <TextInput label="Where" placeholder="Burlington, Vermont" value={draft.location ?? ""} onChange={(e) => setDraft({ ...draft, location: e.currentTarget.value })} />
            </Group>
            <Group grow>
              <NumberInput label="New leads per run" min={1} max={25} value={draft.leads_per_run ?? 5} onChange={(v) => setDraft({ ...draft, leads_per_run: Number(v) || 5 })} />
              <NumberInput label="Effort (steps per run)" description="More steps, more searching and cost" min={5} max={120} value={draft.max_steps ?? 30} onChange={(v) => setDraft({ ...draft, max_steps: Number(v) || 30 })} />
            </Group>
            <TagsInput label="Extra sources (MCP servers)" description="Web search and page reading are always on. Add a server name for more, e.g. a search API."
                       value={draft.servers ?? []} onChange={(v) => setDraft({ ...draft, servers: v })} />
            <Group justify="flex-end" mt="sm">
              <Button variant="default" onClick={() => setDraft(null)}>Cancel</Button>
              <Button disabled={!draft.title?.trim() || !draft.goal?.trim()} onClick={() => saveTask(draft)}>{draft.id ? "Save" : "Add task"}</Button>
            </Group>
          </Stack>
        )}
      </Modal>
    </div>
  );
}
