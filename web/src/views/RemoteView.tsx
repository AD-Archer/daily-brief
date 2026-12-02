import { useCallback, useEffect, useState } from "react";
import { ActionIcon, Button, CopyButton, Group, Loader, MultiSelect, Stack, Text, TextInput, Title, Tooltip } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconCheck, IconCopy, IconLogout, IconPlus } from "@tabler/icons-react";
import { api, forgetToken, getToken, type JobsOverview, type JobToken } from "../api";
import { OpsTabs, when } from "../ui/ops";

const SCOPES = [
  { value: "build", label: "Build the paper" },
  { value: "send", label: "Send to Kindle" },
  { value: "travel_scan", label: "Scan travel" },
  { value: "sections", label: "Build sections" },
  { value: "backup", label: "Back up" },
  { value: "export", label: "Export" },
  { value: "clippings", label: "Save clippings" },
  { value: "highlights", label: "Send highlights" },
];
const scopeLabel = (v: string) => SCOPES.find((s) => s.value === v)?.label ?? v;
type Created = { id: number; name: string; jobs: string[] | null; token: string };

export function CopyLine({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <Text size="sm" fw={500} mb={4}>{label}</Text>
      <Group gap={6} wrap="nowrap" align="flex-start">
        <Text className="mono-wrap" style={{ flex: 1, minWidth: 0 }}>{value}</Text>
        <CopyButton value={value} timeout={1500}>
          {({ copied, copy }) => (
            <Tooltip label={copied ? "Copied" : "Copy"}>
              <ActionIcon variant="subtle" color={copied ? "slate" : "pencil"} onClick={copy} aria-label={`Copy ${label.toLowerCase()}`}>
                {copied ? <IconCheck size={16} /> : <IconCopy size={16} />}
              </ActionIcon>
            </Tooltip>
          )}
        </CopyButton>
      </Group>
    </div>
  );
}

export default function RemoteView({ base, onSignOut }: { base: string; onSignOut: () => void }) {
  const [data, setData] = useState<JobsOverview | null>(null);
  const [name, setName] = useState("");
  const [scope, setScope] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState<Created | null>(null);

  const load = useCallback(async () => setData(await api<JobsOverview>("/jobs")), []);
  useEffect(() => {
    load().catch(() => {});
  }, [load]);

  async function create() {
    setBusy(true);
    try {
      const r = await api<Created>("/jobs/tokens", { method: "POST", body: { name: name.trim() || "phone", jobs: scope.length ? scope : null } });
      setCreated(r);
      setName("");
      setScope([]);
      await load();
    } catch (e) {
      notifications.show({ color: "proof", title: "No token made", message: String(e) });
    } finally {
      setBusy(false);
    }
  }

  async function revoke(t: JobToken) {
    if (!confirm(`Revoke “${t.name}”? Links and shortcuts that use it stop working.`)) return;
    try {
      await api(`/jobs/tokens/${t.id}`, { method: "DELETE" });
      if (created?.id === t.id) setCreated(null);
      await load();
    } catch (e) {
      notifications.show({ color: "proof", title: "Not revoked", message: String(e) });
    }
  }

  const sec = data?.security;
  const can = (t: Created, job: string) => !t.jobs || t.jobs.includes(job);
  return (
    <div className="page" style={{ maxWidth: 960 }}>
      <div className="page-head">
        <Title order={1}>Operations</Title>
        <OpsTabs current="remote" />
        <Text c="dimmed" mt="md" className="measure">
          Start the paper from your phone, a home-screen bookmark or a Shortcut. Job tokens can only start jobs and save
          clippings: they can't read or change the paper's settings.
        </Text>
      </div>

      <div className="leaf">
        <section className="group">
          <div>
            <h2 className="group-title">Job tokens</h2>
            <p className="group-note">Make one per device, so you can revoke a lost phone without touching the others.</p>
          </div>
          <Stack gap="md">
            {created && (
              <div className="reveal" role="status">
                <Stack gap="md">
                  <div>
                    <Text fw={600}>“{created.name}” is ready</Text>
                    <Text size="sm">Copy what you need now. The token is shown only this once.</Text>
                  </div>
                  <CopyLine label="Token" value={created.token} />
                  {["build", "send", "travel_scan"].some((j) => can(created, j)) && <CopyLine label="Phone control page" value={`${base}/control?token=${created.token}`} />}
                  {(["build", "send", "travel_scan"] as const).filter((j) => can(created, j)).map((j) => (
                    <CopyLine key={j} label={`${scopeLabel(j)} link`} value={`${base}/run/${j}?token=${created.token}`} />
                  ))}
                  {can(created, "clippings") && (
                    <CopyLine label="Save-for-later link (share sheet)" value={`${base}/api/clippings/add?token=${created.token}&url=`} />
                  )}
                  <Text size="xs" c="dimmed">
                    The share link takes the page address after <Text span ff="monospace" size="xs">url=</Text>, and an optional
                    <Text span ff="monospace" size="xs"> &note=</Text>. Run links answer with a short page, or JSON with
                    <Text span ff="monospace" size="xs"> &format=json</Text>.
                  </Text>
                  <Button size="sm" variant="default" w="fit-content" onClick={() => setCreated(null)}>Done</Button>
                </Stack>
              </div>
            )}

            {!data ? <Loader /> : data.tokens.length === 0 ? (
              <Text size="sm" c="dimmed">No job tokens yet.</Text>
            ) : (
              <div className="rows">
                {data.tokens.map((t) => (
                  <div key={t.id} className="row">
                    <div style={{ minWidth: 0 }}>
                      <Group gap={8} wrap="wrap"><Text fw={500}>{t.name}</Text><Text className="mono-wrap" c="dimmed">{t.hint}</Text></Group>
                      <Text className="row-meta">
                        {t.jobs?.length ? t.jobs.map(scopeLabel).join(", ") : "Any job"}. Made {when(t.created_at)}
                        {t.last_used_at ? `, last used ${when(t.last_used_at)}` : ", not used yet"}.
                      </Text>
                    </div>
                    <Button size="compact-sm" variant="subtle" color="proof" onClick={() => revoke(t)}>Revoke</Button>
                  </div>
                ))}
              </div>
            )}

            <Stack gap="sm" pt="xs">
              <Text size="sm" fw={500}>Make a token</Text>
              <Group align="flex-end" gap="sm" wrap="wrap">
                <TextInput label="Name" placeholder="My phone" value={name} onChange={(e) => setName(e.currentTarget.value)} style={{ flex: "1 1 180px" }} />
                <MultiSelect label="It may" placeholder={scope.length ? "" : "Do any job"} data={SCOPES} value={scope} onChange={setScope}
                             style={{ flex: "2 1 260px" }} clearable />
                <Button leftSection={busy ? <Loader size={14} color="white" /> : <IconPlus size={16} />} disabled={busy} onClick={create}>Make token</Button>
              </Group>
            </Stack>
          </Stack>
        </section>

        <section className="group">
          <div>
            <h2 className="group-title">The admin token</h2>
            <p className="group-note">Opens this editor and the paper's MCP server. It lives in .env as ADMIN_TOKEN.</p>
          </div>
          <Stack gap="sm">
            {sec?.warning && <div className="draft-note"><Text size="sm">{sec.warning}</Text></div>}
            <Group gap={8}>
              <span className="dot" data-tone={sec?.admin_token === "set" ? "ok" : "look"} />
              <Text size="sm">
                {sec?.admin_token === "set" ? "Set. This browser remembers it." : sec?.admin_token === "off"
                  ? "Off: anyone who can reach this server can change the paper." : "Not set."}
              </Text>
            </Group>
            {sec?.admin_token === "set" && getToken() && (
              <Button variant="default" w="fit-content" leftSection={<IconLogout size={16} />}
                      onClick={() => { forgetToken(); onSignOut(); }}>Forget it on this browser</Button>
            )}
            <Text size="xs" c="dimmed">
              To change it, edit ADMIN_TOKEN in .env and restart the server. Never paste it into a run link; use a job token.
            </Text>
          </Stack>
        </section>
      </div>
    </div>
  );
}
