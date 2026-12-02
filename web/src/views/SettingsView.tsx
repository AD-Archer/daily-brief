import { useMemo } from "react";
import { Anchor, Code, Input, NumberInput, SegmentedControl, Select, SimpleGrid, Stack, Switch, Text, TextInput, Title } from "@mantine/core";
import { setIn } from "../api";
import { EnvField } from "../ui/EnvField";
import type { SettingsApi } from "../App";

// The language the paper is written in (the EPUB's and web page's lang), as a BCP 47 code.
const LANGUAGES = [
  ["en", "English"], ["en-GB", "English (UK)"], ["de", "German"], ["es", "Spanish"], ["fr", "French"], ["it", "Italian"],
  ["nl", "Dutch"], ["pt", "Portuguese"], ["sv", "Swedish"], ["da", "Danish"], ["nb", "Norwegian"], ["fi", "Finnish"],
  ["pl", "Polish"], ["ga", "Irish"], ["ja", "Japanese"], ["zh", "Chinese"],
].map(([value, label]) => ({ value, label: `${label} (${value})` }));

export default function SettingsView({ s }: { s: SettingsApi }) {
  const paper = s.draft.paper || {};
  const kindle = s.draft.delivery?.kindle || {};
  const sch = s.draft.schedule || {};
  const setPaper = (k: string, v: unknown) => s.update((c) => setIn(c, ["paper", k], v));
  const setKindle = (k: string, v: unknown) => s.update((c) => setIn(c, ["delivery", "kindle", k], v));
  const zones = useMemo(() => {
    try {
      return (Intl as unknown as { supportedValuesOf: (k: string) => string[] }).supportedValuesOf("timeZone");
    } catch {
      return [];
    }
  }, []);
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
            <h2 className="group-title">Formats</h2>
            <p className="group-note">Besides the web page and the EPUB, each edition can be a PDF for printing or a reMarkable.</p>
          </div>
          <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
            <Input.Wrapper label="PDF" description="Page size, or no PDF at all.">
              <SegmentedControl mt={4} fullWidth value={String(paper.pdf ?? "letter")}
                                data={[{ value: "letter", label: "Letter" }, { value: "a5", label: "A5" }, { value: "off", label: "Off" }]}
                                onChange={(v) => setPaper("pdf", v === "letter" ? undefined : v)} />
            </Input.Wrapper>
            <Select label="Language" description="Tells e-readers which dictionary and hyphenation to use." searchable
                    data={LANGUAGES.some((l) => l.value === String(paper.language ?? "en")) ? LANGUAGES
                      : [...LANGUAGES, { value: String(paper.language), label: String(paper.language) }]}
                    value={String(paper.language ?? "en")} allowDeselect={false}
                    onChange={(v) => v && setPaper("language", v === "en" ? undefined : v)} />
          </SimpleGrid>
        </section>

        <section className="group">
          <div>
            <h2 className="group-title">Schedule</h2>
            <p className="group-note">When the paper is built, sent and backed up, and when the calendar is read for trips.</p>
          </div>
          <Stack gap="xs" align="flex-start">
            {[["build", "Build"], ["send", "Send"], ["travel_scan", "Travel scan"], ["backup", "Back up"]].map(([k, l]) => (
              <Text key={k} size="sm"><Text span c="dimmed">{l}:</Text> {sch[k] === undefined ? (k === "backup" ? "every day at 3:00" : "off") : String(sch[k] || "off")}</Text>
            ))}
            <Anchor href="#jobs" size="sm" mt={4}>Change schedules in Operations</Anchor>
          </Stack>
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
