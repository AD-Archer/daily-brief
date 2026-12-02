import { useCallback, useEffect, useState } from "react";
import { Badge, Box, Button, Group, Loader, Stack, Text, Timeline, Title, UnstyledButton, Collapse } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconRestore } from "@tabler/icons-react";
import { api, type Commit } from "../api";

const label = (p: string) => (p === "config.yaml" ? "Settings" : p === "sections/pages.yaml" ? "Pages"
  : p === "sections/itinerary.yaml" ? "Travel" : p.replace(/^sections\//, "").replace(/\.md$/, "").replace(/^\d+-/, ""));
const when = (iso: string) => {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
};

export default function HistoryView({ path, onClearPath, onRestored }: { path: string | null; onClearPath: () => void; onRestored: () => void }) {
  const [commits, setCommits] = useState<Commit[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [diffs, setDiffs] = useState<Record<string, string>>({});
  const q = path ? `?path=${encodeURIComponent(path)}` : "";

  const load = useCallback(async () => {
    setCommits(null);
    setCommits((await api<{ commits: Commit[] }>(`/history${q}`)).commits);
  }, [q]);
  useEffect(() => {
    load();
  }, [load]);

  async function toggle(c: Commit) {
    setOpen((o) => (o === c.commit ? null : c.commit));
    if (diffs[c.commit] === undefined) {
      const r = await api<{ diff: string }>(`/history/${c.commit}${q}`);
      setDiffs((d) => ({ ...d, [c.commit]: r.diff }));
    }
  }
  async function restore(c: Commit, file: string) {
    if (!confirm(`Put ${label(file)} back the way it was at “${c.subject}”? This is recorded too, so you can undo it.`)) return;
    try {
      await api("/history/restore", { method: "POST", body: { commit: c.commit, path: file } });
      notifications.show({ title: "Restored", message: `${label(file)} is back to that version.` });
      onRestored();
      load();
    } catch (e) {
      notifications.show({ color: "proof", title: "Not restored", message: String(e) });
    }
  }

  return (
    <div className="page" style={{ maxWidth: 960 }}>
      <Group className="page-head" justify="space-between" align="flex-end" gap="md">
        <div>
          <Title order={1}>{path ? `History of ${label(path)}` : "History"}</Title>
          <Text c="dimmed" mt={6} className="measure">
            Every change to sections, pages, travel and settings, grouped and described by your small-jobs model. Secrets in
            .env are never recorded. Open a change to see it and put any file back.
          </Text>
        </div>
        {path && <Button variant="default" onClick={onClearPath}>Show all changes</Button>}
      </Group>
      <div className="leaf">
      {!commits ? <Loader /> : commits.length === 0 ? <Text c="dimmed">Nothing recorded yet. Changes appear here a few seconds after you make them.</Text> : (
        <Timeline bulletSize={12} lineWidth={2}>
          {commits.map((c, i) => (
            <Timeline.Item key={c.commit} title={
              <UnstyledButton onClick={() => toggle(c)} aria-expanded={open === c.commit} style={{ borderRadius: 6 }}>
                <Text fw={600} c={open === c.commit ? "slate" : undefined}>{c.subject}</Text>
              </UnstyledButton>
            }>
              <Group gap={6} mt={4}>
                <Text size="xs" c="dimmed" className="tnum" mr={4}>{when(c.date)}</Text>
                {c.files.slice(0, 5).map((f) => <Badge key={f.path} size="sm" fw={500} color={f.status === "A" ? "slate" : f.status === "D" ? "proof" : "pencil"}>{f.status === "A" ? "Added " : f.status === "D" ? "Deleted " : ""}{label(f.path)}</Badge>)}
                {c.files.length > 5 && <Badge size="sm" fw={500} color="pencil">and {c.files.length - 5} more</Badge>}
              </Group>
              <Collapse in={open === c.commit}>
                <Stack gap="xs" mt="sm">
                  {c.body && <Text size="sm" c="dimmed" style={{ whiteSpace: "pre-wrap" }}>{c.body}</Text>}
                  {(i > 0 || path) && (
                    <Group gap="xs">
                      {c.files.map((f) => (
                        <Button key={f.path} size="xs" variant="light" leftSection={<IconRestore size={14} />} onClick={() => restore(c, f.path)}>
                          Put {label(f.path)} back to this
                        </Button>
                      ))}
                    </Group>
                  )}
                  <Box p="sm" className="well" style={{ maxHeight: 420, overflow: "auto" }}>
                    {diffs[c.commit] === undefined ? <Loader size="xs" /> : <Diff text={diffs[c.commit]} />}
                  </Box>
                </Stack>
              </Collapse>
            </Timeline.Item>
          ))}
        </Timeline>
      )}
      </div>
    </div>
  );
}

function Diff({ text }: { text: string }) {
  if (!text.trim()) return <Text size="sm" c="dimmed">No text changes.</Text>;
  return (
    <pre className="diff">
      {text.split("\n").map((l, i) => {
        const cls = /^(\+\+\+|---|diff |index )/.test(l) ? "meta" : l.startsWith("+") ? "add" : l.startsWith("-") ? "del" : l.startsWith("@@") ? "hunk" : "";
        return <span key={i} className={cls}>{l + "\n"}</span>;
      })}
    </pre>
  );
}
