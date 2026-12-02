import { useState } from "react";
import { Button, Loader, Stack, Switch, Text, Title } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconBell } from "@tabler/icons-react";
import { api, setIn } from "../api";
import { EnvField } from "../ui/EnvField";
import { OpsTabs } from "../ui/ops";
import type { SettingsApi } from "../App";

const TOGGLES: [string, string, string][] = [
  ["on_failure", "A build or another job failed", "Including scheduled ones nobody was watching."],
  ["on_source_offline", "A source was unreachable", "An MCP server didn't answer during a build."],
  ["on_model_failover", "A backup model stepped in", "A model failed and the next one on its list answered."],
  ["on_ready", "The paper is ready", "With the day's headline."],
];

export default function AlertsView({ s }: { s: SettingsApi }) {
  const ntfy = s.draft.alerts?.ntfy || {};
  const set = (k: string, v: unknown) => s.update((c) => setIn(c, ["alerts", "ntfy", k], v));
  const [testing, setTesting] = useState(false);
  const hasUrl = /^https?:\/\//.test(String(ntfy.url ?? "")) || /^\$\{/.test(String(ntfy.url ?? ""));

  async function test() {
    setTesting(true);
    try {
      await s.saveIfDirty();
      await api("/alerts/test", { method: "POST" });
      notifications.show({ title: "Test alert sent", message: "It should be on your phone now." });
    } catch (e) {
      notifications.show({ color: "proof", title: "No alert sent", message: String(e).replace(/^Error: /, "") });
    } finally {
      setTesting(false);
    }
  }

  return (
    <div className="page" style={{ maxWidth: 960 }}>
      <div className="page-head">
        <Title order={1}>Operations</Title>
        <OpsTabs current="alerts" />
        <Text c="dimmed" mt="md" className="measure">
          Push notifications through ntfy, so you hear about a problem before you open an empty paper. The same alert is
          held back for a few hours instead of repeating.
        </Text>
      </div>

      <div className="leaf">
        <section className="group">
          <div>
            <h2 className="group-title">Where alerts go</h2>
            <p className="group-note">An ntfy topic on ntfy.sh or your own server. Subscribe to it in the ntfy app on your phone.</p>
          </div>
          <Stack gap="md">
            <EnvField label="Topic address" mono placeholder="https://ntfy.sh/my-paper-8c1f" value={ntfy.url} onChange={(v) => set("url", v)}
                      description="Pick a long, hard-to-guess topic name: anyone who knows it can read the alerts." />
            <EnvField label="Access token" mono value={ntfy.token} onChange={(v) => set("token", v || undefined)}
                      description="Only for a protected topic. Better kept in .env as ${NTFY_TOKEN}." />
            <div>
              <Button variant="default" leftSection={testing ? <Loader size={14} /> : <IconBell size={16} />} disabled={testing || !hasUrl} onClick={test}>
                Send a test alert
              </Button>
              {!hasUrl && <Text size="xs" c="dimmed" mt={6}>Add a topic address first.</Text>}
            </div>
          </Stack>
        </section>

        <section className="group">
          <div>
            <h2 className="group-title">What to hear about</h2>
            <p className="group-note">Each is on until you turn it off.</p>
          </div>
          <Stack gap="lg">
            {TOGGLES.map(([key, label, hint]) => (
              <Switch key={key} label={label} description={hint} checked={ntfy[key] !== false}
                      onChange={(e) => set(key, e.currentTarget.checked ? undefined : false)} />
            ))}
          </Stack>
        </section>
      </div>
      <Text size="xs" c="dimmed" mt="md" aria-live="polite">
        {s.saveState === "saving" ? "Saving" : s.saveState === "saved" ? "All changes saved" : ""}
      </Text>
    </div>
  );
}
