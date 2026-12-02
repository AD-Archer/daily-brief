import { useMemo } from "react";
import { Code, Group, NumberInput, Paper, Select, SimpleGrid, Stack, Switch, Text, TextInput, Title } from "@mantine/core";
import { setIn } from "../api";
import { EnvField } from "../ui/EnvField";
import type { SettingsApi } from "../App";

const DAYS = [["mon", "Monday"], ["tue", "Tuesday"], ["wed", "Wednesday"], ["thu", "Thursday"], ["fri", "Friday"], ["sat", "Saturday"], ["sun", "Sunday"]];

export default function SettingsView({ s }: { s: SettingsApi }) {
  const paper = s.draft.paper || {};
  const kindle = s.draft.delivery?.kindle || {};
  const sch = s.draft.schedule || {};
  const setPaper = (k: string, v: unknown) => s.update((c) => setIn(c, ["paper", k], v));
  const setKindle = (k: string, v: unknown) => s.update((c) => setIn(c, ["delivery", "kindle", k], v));
  const setSch = (k: string, v: string) => s.update((c) => setIn(c, ["schedule", k], v));
  const zones = useMemo(() => {
    try {
      return (Intl as unknown as { supportedValuesOf: (k: string) => string[] }).supportedValuesOf("timeZone");
    } catch {
      return [];
    }
  }, []);
  const [scanDay, scanTime] = String(sch.travel_scan || "sun 18:00").split(" ");
  const base = String(paper.base_url || "").replace(/\/$/, "") || window.location.origin;
  const card = { withBorder: true, radius: "md", p: "lg", style: { background: "var(--sheet)" } } as const;

  return (
    <Stack maw={820} gap="lg">
      <div>
        <Title order={1}>Settings</Title>
        <Text c="dimmed" mt={6}>Changes save as you type.</Text>
      </div>

      <Paper {...card}>
        <Stack>
          <Title order={3}>The paper</Title>
          <SimpleGrid cols={{ base: 1, sm: 2 }}>
            <TextInput label="Name" value={paper.title ?? ""} onChange={(e) => setPaper("title", e.currentTarget.value)} />
            <TextInput label="Written for" value={paper.owner ?? ""} onChange={(e) => setPaper("owner", e.currentTarget.value)} />
            <Select label="Timezone" searchable data={zones} value={paper.timezone ?? null} onChange={(v) => v && setPaper("timezone", v)} />
            <NumberInput label="Editions kept in the feeds" min={1} value={paper.keep_editions ?? ""} onChange={(v) => setPaper("keep_editions", v === "" ? undefined : Number(v))} />
          </SimpleGrid>
          <EnvField label="Address of this server" description="How your e-reader reaches it. Used for links in the feeds." mono
                    value={paper.base_url} onChange={(v) => setPaper("base_url", v)} />
        </Stack>
      </Paper>

      <Paper {...card}>
        <Stack>
          <Title order={3}>Schedule</Title>
          <SimpleGrid cols={{ base: 1, sm: 2 }}>
            <TextInput type="time" label="Build the paper every day at" description="Leave empty to build only by hand."
                       value={sch.build ?? ""} onChange={(e) => setSch("build", e.currentTarget.value)} />
            <Group grow align="flex-end">
              <Select label="Scan the calendar for trips every" data={DAYS.map(([v, l]) => ({ value: v, label: l }))} value={scanDay} allowDeselect={false}
                      onChange={(v) => setSch("travel_scan", `${v} ${scanTime || "18:00"}`)} />
              <TextInput type="time" aria-label="Scan time" value={scanTime ?? ""} onChange={(e) => setSch("travel_scan", `${scanDay} ${e.currentTarget.value}`)} />
            </Group>
          </SimpleGrid>
        </Stack>
      </Paper>

      <Paper {...card}>
        <Stack>
          <Group justify="space-between">
            <Title order={3}>Send to Kindle</Title>
            <Switch label={kindle.enabled ? "On" : "Off"} checked={!!kindle.enabled} onChange={(e) => setKindle("enabled", e.currentTarget.checked)} />
          </Group>
          <Text size="sm" c="dimmed" className="measure">
            Each day's EPUB is emailed to your Kindle address. Add the sending address to Amazon's approved personal document list first.
          </Text>
          <SimpleGrid cols={{ base: 1, sm: 2 }}>
            <EnvField label="Kindle address" mono value={kindle.to} onChange={(v) => setKindle("to", v)} placeholder="name@kindle.com" />
            <EnvField label="Mail server" mono value={kindle.smtp_host} onChange={(v) => setKindle("smtp_host", v)} />
            <EnvField label="Port" mono value={kindle.smtp_port} onChange={(v) => setKindle("smtp_port", v)} />
            <EnvField label="Username" mono value={kindle.smtp_user} onChange={(v) => setKindle("smtp_user", v)} />
            <EnvField label="Password" mono value={kindle.smtp_password} onChange={(v) => setKindle("smtp_password", v)} />
          </SimpleGrid>
        </Stack>
      </Paper>

      <Paper {...card}>
        <Stack gap="sm">
          <Title order={3}>Reading and connecting</Title>
          <Text size="sm">KOReader catalog (OPDS): <Code>{base}/opds.xml</Code></Text>
          <Text size="sm">RSS: <Code>{base}/feed.xml</Code></Text>
          <Text size="sm">Let Claude or another MCP client read and edit the paper:</Text>
          <Code block>{`claude mcp add --transport http daily-brief ${base}/mcp/`}</Code>
          <Text size="xs" c="dimmed">If ADMIN_TOKEN is set, add {`--header "Authorization: Bearer YOUR_TOKEN"`}. Locally, kindle-update mcp serves the same tools over stdio.</Text>
        </Stack>
      </Paper>
    </Stack>
  );
}
