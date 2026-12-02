import { useState } from "react";
import {
  Accordion, ActionIcon, Button, Group, MultiSelect, SegmentedControl, Stack, Switch, Text, Textarea,
  TextInput, Title, Tooltip,
} from "@mantine/core";
import { IconPlugConnected, IconPlus, IconRefresh, IconTrash } from "@tabler/icons-react";
import { setIn, type Config } from "../api";
import { EnvField } from "../ui/EnvField";
import type { SettingsApi, Shared } from "../App";

type Transport = "http" | "sse" | "stdio";
const transportOf = (spec: Config): Transport => (spec.command !== undefined ? "stdio" : spec.transport === "sse" ? "sse" : "http");

export default function SourcesView({ s, shared }: { s: SettingsApi; shared: Shared }) {
  const servers: Record<string, Config> = s.draft.mcp_servers || {};
  const [name, setName] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const setServer = (n: string, spec: Config | undefined) => s.update((c) => setIn(c, ["mcp_servers", n], spec));

  async function reconnect(n: string) {
    setBusy(n);
    try {
      await s.saveIfDirty();
      await shared.refreshCatalog(n);
    } finally {
      setBusy(null);
    }
  }
  function add() {
    const input = name.trim();
    if (!input) return;
    const isUrl = /^https?:\/\//i.test(input);
    let n = isUrl ? "server" : input.replace(/[^A-Za-z0-9_-]/g, "_");
    if (isUrl) for (let i = 2; servers[n]; i++) n = `server${i}`;
    if (servers[n] || n === "builtin") return;
    setServer(n, { url: isUrl ? input : "" });
    setName("");
  }

  return (
    <div className="page" style={{ maxWidth: 960 }}>
      <div className="page-head">
        <Title order={1}>Sources</Title>
        <Text c="dimmed" mt={6} className="measure">
          The MCP servers your AI sections read from. Choose which of each server's tools are allowed at all; each section
          then picks from these. To keep a secret out of the config, write {"${NAME}"} in a field and it moves to .env.
        </Text>
      </div>

      <div className="leaf">

      {Object.entries(servers).map(([n, spec]) => {
        const info = shared.catalog[n];
        const t = transportOf(spec || {});
        const allow: string[] = spec?.tools || [];
        const deny: string[] = spec?.exclude || [];
        const mode = allow.length ? "only" : deny.length ? "except" : "all";
        const tools = (info?.tools ?? []).map((x) => ({ value: x.name, label: x.name }));
        const setMode = (m: string) => {
          const next: Config = { ...spec };
          delete next.tools;
          delete next.exclude;
          if (m === "only") next.tools = deny.length ? tools.map((x) => x.value).filter((x) => !deny.includes(x)) : [];
          if (m === "except") next.exclude = [];
          setServer(n, next);
        };
        return (
          <section key={n} className="group" aria-label={n}>
            <div>
              <h2 className="group-title" style={{ overflowWrap: "anywhere" }}>{n}</h2>
              <Group gap={8} mt={8} wrap="nowrap">
                {info ? (info.ok ? <><span className="dot" data-tone="ok" /><Text size="sm" c="dimmed">Connected, {info.tools.length} tools</Text></>
                                 : <Tooltip label={info.error} multiline w={340}><Group gap={8} wrap="nowrap"><span className="dot" data-tone="bad" /><Text size="sm" c="proof">Not connected</Text></Group></Tooltip>)
                      : <><span className="dot" /><Text size="sm" c="dimmed">Checking</Text></>}
              </Group>
              <Group gap={4} mt="sm" wrap="nowrap">
                <Switch size="sm" mr="xs" label={spec?.enabled !== false ? "On" : "Off"} checked={spec?.enabled !== false} onChange={(e) => setServer(n, setIn(spec, ["enabled"], e.currentTarget.checked ? undefined : false))} />
                <Tooltip label="Reconnect and reload its tools"><ActionIcon variant="subtle" color="pencil" size="lg" loading={busy === n} aria-label={`Reconnect ${n}`} onClick={() => reconnect(n)}><IconRefresh size={17} /></ActionIcon></Tooltip>
                <Tooltip label="Remove this source"><ActionIcon variant="subtle" color="pencil" size="lg" aria-label={`Remove ${n}`} onClick={() => confirm(`Remove ${n}?`) && setServer(n, undefined)}><IconTrash size={17} /></ActionIcon></Tooltip>
              </Group>
            </div>
            <Stack gap="md">

              <Stack gap={6}>
                <Text fw={500} size="sm">Tools agents may use</Text>
                <SegmentedControl w="fit-content" size="xs" value={mode} onChange={setMode}
                                  data={[{ value: "all", label: "All of them" }, { value: "only", label: "Only these" }, { value: "except", label: "All except" }]} />
                {mode !== "all" && (
                  <MultiSelect
                    data={tools} searchable clearable maxDropdownHeight={300} comboboxProps={{ withinPortal: true }}
                    value={mode === "only" ? allow : deny}
                    placeholder={mode === "only" ? "Pick the tools agents may use" : "Pick tools to hide (for example ones that change things)"}
                    onChange={(v) => setServer(n, { ...spec, ...(mode === "only" ? { tools: v } : { exclude: v }) })}
                    renderOption={({ option }) => {
                      const d = info?.tools.find((x) => x.name === option.value)?.description ?? "";
                      return <div><Text size="sm" ff="monospace">{option.value}</Text><Text size="xs" c="dimmed" lineClamp={1}>{d.split("\n")[0]}</Text></div>;
                    }}
                  />
                )}
              </Stack>

              <Accordion variant="contained" defaultValue={info && !info.ok ? "conn" : null}>
                <Accordion.Item value="conn">
                  <Accordion.Control icon={<IconPlugConnected size={16} />}>Connection</Accordion.Control>
                  <Accordion.Panel>
                    <Stack gap="sm">
                      <SegmentedControl w="fit-content" size="xs" value={t}
                        data={[{ value: "http", label: "HTTP" }, { value: "sse", label: "SSE" }, { value: "stdio", label: "Local command" }]}
                        onChange={(opt) => {
                          const base: Config = { ...spec };
                          if (opt === "stdio") { delete base.url; delete base.transport; delete base.headers; setServer(n, { ...base, command: base.command ?? "", args: base.args ?? [] }); }
                          else { delete base.command; delete base.args; delete base.env; if (opt === "sse") base.transport = "sse"; else delete base.transport; setServer(n, { ...base, url: base.url ?? "" }); }
                        }} />
                      {t === "stdio" ? (
                        <>
                          <EnvField label="Command" mono value={spec.command} onChange={(v) => setServer(n, { ...spec, command: v })} placeholder="npx" />
                          <Textarea label="Arguments" description="One per line." autosize minRows={2} styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)" } }}
                                    value={(spec.args || []).join("\n")} onChange={(e) => setServer(n, { ...spec, args: e.currentTarget.value.split("\n").filter(Boolean) })} />
                          <Pairs label="Environment" values={spec.env || {}} onChange={(env) => setServer(n, setIn(spec, ["env"], Object.keys(env).length ? env : undefined))} />
                        </>
                      ) : (
                        <>
                          <EnvField label="URL" mono value={spec.url} onChange={(v) => setServer(n, { ...spec, url: v })} placeholder="https://example.com/mcp" />
                          <Pairs label="Headers" values={spec.headers || {}} onChange={(h) => setServer(n, setIn(spec, ["headers"], Object.keys(h).length ? h : undefined))} />
                        </>
                      )}
                    </Stack>
                  </Accordion.Panel>
                </Accordion.Item>
              </Accordion>
            </Stack>
          </section>
        );
      })}

        <section className="group">
          <div>
            <h2 className="group-title">Add a source</h2>
            <p className="group-note">Weather and RSS are built in and need no source.</p>
          </div>
          <Group wrap="wrap" gap="sm">
            <TextInput style={{ flex: "1 1 240px" }} aria-label="New source" placeholder="A name, or paste the server's URL" value={name}
                       onChange={(e) => setName(e.currentTarget.value)} onKeyDown={(e) => e.key === "Enter" && add()} />
            <Button leftSection={<IconPlus size={15} />} disabled={!name.trim()} onClick={add}>Add source</Button>
          </Group>
        </section>
      </div>
    </div>
  );
}

function Pairs({ label, values, onChange }: { label: string; values: Record<string, string>; onChange: (v: Record<string, string>) => void }) {
  const [k, setK] = useState("");
  return (
    <Stack gap={6}>
      <Text fw={500} size="sm">{label}</Text>
      {Object.entries(values).map(([key, v]) => (
        <Group key={key} align="flex-end" wrap="nowrap">
          <div style={{ flex: 1 }}><EnvField label={key} mono value={v} onChange={(nv) => onChange({ ...values, [key]: nv })} /></div>
          <ActionIcon variant="subtle" color="pencil" size="lg" aria-label={`Remove ${key}`} onClick={() => { const c = { ...values }; delete c[key]; onChange(c); }}><IconTrash size={16} /></ActionIcon>
        </Group>
      ))}
      <Group wrap="nowrap">
        <TextInput style={{ flex: 1, minWidth: 0 }} aria-label={`New ${label === "Headers" ? "header" : "variable"} name`} placeholder={label === "Headers" ? "Authorization" : "NAME"} value={k} onChange={(e) => setK(e.currentTarget.value)} styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)" } }} />
        <Button variant="default" size="sm" style={{ flex: "none" }} disabled={!k.trim() || k in values} onClick={() => (onChange({ ...values, [k.trim()]: "" }), setK(""))}>Add {label === "Headers" ? "header" : "variable"}</Button>
      </Group>
    </Stack>
  );
}
