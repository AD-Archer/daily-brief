import { Checkbox, Group, MultiSelect, Stack, Text } from "@mantine/core";
import { toolMatches, type Catalog } from "../api";

/**
 * A section's tools: one row per MCP server, each with a dropdown of that server's tools.
 * Unticked server = not used. Ticked with nothing picked = every tool on that server.
 * Stored as `servers` + `tools` ("server.tool").
 */
export function ToolsBySource(props: {
  catalog: Catalog;
  servers: string[] | "all" | undefined;
  tools: string[] | undefined;
  onChange: (v: { servers: string[] | undefined; tools: string[] | undefined }) => void;
  loading?: boolean;
}) {
  const names = Object.keys(props.catalog);
  const all = props.servers === undefined || props.servers === "all";
  const using = (s: string) => all || (props.servers as string[]).includes(s);
  const picked = (s: string) =>
    (props.catalog[s]?.tools ?? [])
      .filter((t) => props.tools?.length && toolMatches(s, t.name, props.tools))
      .map((t) => t.name);

  function commit(next: Record<string, { on: boolean; tools: string[] }>) {
    const servers = names.filter((s) => next[s].on);
    const restricted = servers.filter((s) => next[s].tools.length);
    const tools = restricted.length
      ? servers.flatMap((s) => (next[s].tools.length ? next[s].tools : (props.catalog[s]?.tools ?? []).map((t) => t.name)).map((t) => `${s}.${t}`))
      : undefined;
    props.onChange({ servers: servers.length ? servers : ["builtin"], tools });
  }

  const state = Object.fromEntries(names.map((s) => [s, { on: using(s), tools: picked(s) }]));
  const total = names.reduce((n, s) => n + (state[s].on ? state[s].tools.length || props.catalog[s].tools.length : 0), 0);

  return (
    <Stack gap="xs">
      {props.loading && !names.length && <Text size="sm" c="dimmed">Connecting to your sources…</Text>}
      {names.map((s) => {
        const info = props.catalog[s];
        return (
          <Group key={s} align="flex-start" wrap="wrap" gap="sm" style={{ rowGap: 4 }}>
            <Checkbox
              mt={9}
              checked={state[s].on}
              disabled={!info.ok}
              onChange={(e) => commit({ ...state, [s]: { on: e.currentTarget.checked, tools: [] } })}
              label={<Text size="sm" fw={500} w={110} truncate>{s}</Text>}
            />
            <MultiSelect
              style={{ flex: "1 1 240px", minWidth: 0 }}
              disabled={!state[s].on || !info.ok}
              data={info.tools.map((t) => ({ value: t.name, label: t.name }))}
              value={state[s].tools}
              onChange={(v) => commit({ ...state, [s]: { on: true, tools: v } })}
              placeholder={!info.ok ? `Not connected: ${info.error ?? ""}` : state[s].on ? `All ${info.tools.length} tools` : "Not used"}
              searchable
              clearable
              nothingFoundMessage="No tool by that name"
              maxDropdownHeight={280}
              comboboxProps={{ withinPortal: true }}
              renderOption={({ option }) => {
                const t = info.tools.find((x) => x.name === option.value);
                return (
                  <div>
                    <Text size="sm" ff="monospace">{option.value}</Text>
                    <Text size="xs" c="dimmed" lineClamp={1}>{(t?.description ?? "").split("\n")[0]}</Text>
                  </div>
                );
              }}
            />
          </Group>
        );
      })}
      <Text size="xs" c={total > 25 ? "proof" : "dimmed"}>
        {total} tool{total === 1 ? "" : "s"} available to this section.
        {total > 25 ? " Long tool lists confuse models; pick the few it needs." : ""}
      </Text>
    </Stack>
  );
}
