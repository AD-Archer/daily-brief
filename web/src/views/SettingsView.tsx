import { useMemo } from "react";
import { Code, Group, NumberInput, Select, SimpleGrid, Stack, Switch, Text, TextInput, Title } from "@mantine/core";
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

  return (
    <div className="page" style={{ maxWidth: 960 }}>
      <div className="page-head">
        <Title order={1}>Settings</Title>
        <Text c="dimmed" mt={6}>Changes save as you type.</Text>
      </div>

      <div className="leaf">
        <section className="group">
          <div>
            <h2 className="group-title">The paper</h2>
            <p className="group-note">Its name, who it's for and where it lives.</p>
          </div>
          <Stack gap="md">
            <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
              <TextInput label="Name" value={paper.title ?? ""} onChange={(e) => setPaper("title", e.currentTarget.value)} />
              <TextInput label="Written for" value={paper.owner ?? ""} onChange={(e) => setPaper("owner", e.currentTarget.value)} />
              <Select label="Timezone" searchable data={zones} value={paper.timezone ?? null} onChange={(v) => v && setPaper("timezone", v)} />
              <NumberInput label="Editions kept in the feeds" min={1} value={paper.keep_editions ?? ""} onChange={(v) => setPaper("keep_editions", v === "" ? undefined : Number(v))} />
            </SimpleGrid>
            <EnvField label="Address of this server" description="How your e-reader reaches it. Used for links in the feeds." mono
                      value={paper.base_url} onChange={(v) => setPaper("base_url", v)} />
          </Stack>
        </section>

        <section className="group">
          <div>
            <h2 className="group-title">Schedule</h2>
            <p className="group-note">When the paper is built, and when the calendar is read for trips.</p>
          </div>
          <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
            <TextInput type="time" label="Build the paper every day at" description="Leave empty to build only by hand."
                       value={sch.build ?? ""} onChange={(e) => setSch("build", e.currentTarget.value)} />
            <Group grow align="flex-end" gap="xs" wrap="nowrap">
              <Select label="Scan for trips every" data={DAYS.map(([v, l]) => ({ value: v, label: l }))} value={scanDay} allowDeselect={false}
                      onChange={(v) => setSch("travel_scan", `${v} ${scanTime || "18:00"}`)} />
              <TextInput type="time" aria-label="Scan time" value={scanTime ?? ""} onChange={(e) => setSch("travel_scan", `${scanDay} ${e.currentTarget.value}`)} />
            </Group>
          </SimpleGrid>
        </section>

        <section className="group">
          <div>
            <h2 className="group-title">Send to Kindle</h2>
            <p className="group-note">
              Each day's EPUB is emailed to your Kindle address. Add the sending address to Amazon's approved personal document list first.
            </p>
          </div>
          <Stack gap="md">
            <Switch label={kindle.enabled ? "Sending every day" : "Not sending"} checked={!!kindle.enabled}
                    onChange={(e) => setKindle("enabled", e.currentTarget.checked)} />
            <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
              <EnvField label="Kindle address" mono value={kindle.to} onChange={(v) => setKindle("to", v)} placeholder="name@kindle.com" />
              <EnvField label="Mail server" mono value={kindle.smtp_host} onChange={(v) => setKindle("smtp_host", v)} />
              <EnvField label="Port" mono value={kindle.smtp_port} onChange={(v) => setKindle("smtp_port", v)} />
              <EnvField label="Username" mono value={kindle.smtp_user} onChange={(v) => setKindle("smtp_user", v)} />
              <EnvField label="Password" mono value={kindle.smtp_password} onChange={(v) => setKindle("smtp_password", v)} />
            </SimpleGrid>
          </Stack>
        </section>

        <section className="group">
          <div>
            <h2 className="group-title">Reading and connecting</h2>
            <p className="group-note">Where e-readers and other apps find the paper.</p>
          </div>
          <Stack gap="sm">
            <Text size="sm">KOReader catalog (OPDS): <Code>{base}/opds.xml</Code></Text>
            <Text size="sm">RSS: <Code>{base}/feed.xml</Code></Text>
            <Text size="sm" mt="xs">Let Claude or another MCP client read and edit the paper:</Text>
            <Code block className="well" style={{ whiteSpace: "pre-wrap", wordBreak: "break-all" }}>
              {`claude mcp add --transport http daily-brief ${base}/mcp/`}
            </Code>
            <Text size="xs" c="dimmed">
              If ADMIN_TOKEN is set, add {`--header "Authorization: Bearer YOUR_TOKEN"`}. Locally, kindle-update mcp serves the same tools over stdio.
            </Text>
          </Stack>
        </section>
      </div>
    </div>
  );
}
