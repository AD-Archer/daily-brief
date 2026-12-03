import { useEffect, useMemo, useState } from "react";
import yaml from "js-yaml";
import {
  ActionIcon, Avatar, Button, Group, Input, NumberInput, ScrollArea, SegmentedControl, Select, SimpleGrid,
  Stack, Switch, TagsInput, Text, Textarea, TextInput, UnstyledButton,
} from "@mantine/core";
import { IconArrowDown, IconArrowUp, IconPlus, IconTrash, IconX } from "@tabler/icons-react";
import { api, type Config, type FieldSpec } from "../api";

/** A generator's options as a form (from its OPTIONS_SCHEMA), with a YAML view for everything else. */
export function OptionsForm(props: {
  schema: FieldSpec[];
  value: Config;
  onChange: (v: Config) => void;
  servers: string[];
  defaults?: Config;
}) {
  const [mode, setMode] = useState<"form" | "yaml">("form");
  const [text, setText] = useState("");
  const [err, setErr] = useState("");

  useEffect(() => {
    if (mode === "yaml") setText(yaml.dump(props.value ?? {}, { lineWidth: 110 }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode]);

  const set = (k: string, v: unknown) => {
    const next = { ...props.value };
    if (v === undefined || v === "" || (Array.isArray(v) && !v.length)) delete next[k];
    else next[k] = v;
    props.onChange(next);
  };

  return (
    <Stack gap="lg">
      <Group justify="space-between">
        <Text className="group-title">Options</Text>
        <SegmentedControl size="xs" value={mode} onChange={(v) => setMode(v as "form" | "yaml")}
                          data={[{ value: "form", label: "Form" }, { value: "yaml", label: "YAML" }]} />
      </Group>
      {mode === "yaml" ? (
        <Textarea
          autosize minRows={10} maxRows={30}
          styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)", fontSize: 13 } }}
          value={text}
          error={err ? `${err} Not saved until it's valid.` : undefined}
          description="Saved as you type."
          onChange={(e) => {
            const t = e.currentTarget.value;
            setText(t);
            try {
              const v = yaml.load(t);
              if (v && typeof v === "object" && !Array.isArray(v)) {
                setErr("");
                props.onChange(v as Config);
              } else setErr("Options must be key: value pairs.");
            } catch (x) {
              setErr(String((x as Error).message).split("\n")[0]);
            }
          }}
        />
      ) : (
        props.schema.map((f) => (
          <Field key={f.key} spec={f} value={props.value?.[f.key]} def={props.defaults?.[f.key]}
                 onChange={(v) => set(f.key, v)} servers={props.servers} />
        ))
      )}
    </Stack>
  );
}

function Field({ spec, value, onChange, servers, def, bare }: {
  spec: FieldSpec;
  value: unknown;
  onChange: (v: unknown) => void;
  servers: string[];
  def?: unknown;
  bare?: boolean;
}) {
  const label = bare ? undefined : spec.label;
  const description = bare ? undefined : spec.help;
  const placeholder = def === undefined || def === null || def === "" || typeof def === "object" ? undefined : `Default: ${def}`;
  switch (spec.type) {
    case "bool":
      return <Switch label={spec.label} description={description}
                     checked={value === undefined ? !!def : !!value} onChange={(e) => onChange(e.currentTarget.checked)} />;
    case "number":
      return <NumberInput label={label} description={description} placeholder={placeholder} min={spec.min} max={spec.max}
                          maw={bare ? undefined : 260} value={value === undefined || value === null ? "" : Number(value)}
                          onChange={(v) => onChange(v === "" ? undefined : Number(v))} />;
    case "select":
      return <Select label={label} description={description} maw={bare ? undefined : 260} allowDeselect={false}
                     data={(spec.choices ?? []).map(([v, l]) => ({ value: v, label: l }))}
                     value={String(value ?? def ?? "")} onChange={(v) => onChange(v ?? undefined)} />;
    case "server":
      return <Select label={label} description={description} maw={bare ? undefined : 260} allowDeselect={false}
                     data={servers} value={String(value ?? def ?? "")} onChange={(v) => onChange(v ?? undefined)} />;
    case "tags":
      return <TagsInput label={label} description={description} placeholder="Type and press Enter"
                        value={Array.isArray(value) ? value.map(String) : []} onChange={(v) => onChange(v.length ? v : undefined)} />;
    case "places":
      return <Places label={spec.label} help={spec.help} value={(value as Record<string, string[]>) ?? {}} onChange={onChange} />;
    case "list":
      return <ListField spec={spec} value={Array.isArray(value) ? (value as Config[]) : []} onChange={onChange} servers={servers} />;
    case "teams":
      return <Teams label={spec.label} value={Array.isArray(value) ? (value as { league: string; team: string }[]) : []} onChange={onChange} />;
    default:
      return <TextInput label={label} description={description} placeholder={placeholder} type={spec.type === "date" ? "date" : "text"}
                        value={String(value ?? "")} onChange={(e) => onChange(e.currentTarget.value)} />;
  }
}

function Places({ label, help, value, onChange }: {
  label: string; help?: string; value: Record<string, string[]>; onChange: (v: unknown) => void;
}) {
  const entries = Object.entries(value);
  const [name, setName] = useState("");
  const add = () => {
    const n = name.trim();
    if (n && !value[n]) onChange({ ...value, [n]: [n.split(",")[0]] });
    setName("");
  };
  return (
    <Input.Wrapper label={label} description={help}>
      <Stack gap={6} mt={6}>
        {entries.map(([place, aliases]) => (
          <Group key={place} gap="xs" wrap="nowrap" align="flex-start">
            <TextInput w={230} defaultValue={place} aria-label="Place"
                       onBlur={(e) => {
                         const n = e.currentTarget.value.trim();
                         if (n && n !== place) onChange(Object.fromEntries(entries.map(([k, v]) => [k === place ? n : k, v])));
                       }} />
            <TagsInput style={{ flex: 1 }} aria-label={`Words that mean ${place}`} placeholder="Add a word"
                       value={aliases ?? []} onChange={(v) => onChange({ ...value, [place]: v })} />
            <ActionIcon variant="subtle" color="pencil" mt={4} aria-label={`Remove ${place}`}
                        onClick={() => onChange(Object.fromEntries(entries.filter(([k]) => k !== place)))}>
              <IconTrash size={16} />
            </ActionIcon>
          </Group>
        ))}
        <Group gap="xs">
          <TextInput w={230} placeholder="City, Region" value={name} onChange={(e) => setName(e.currentTarget.value)}
                     onKeyDown={(e) => e.key === "Enter" && add()} aria-label="New place" />
          <Button variant="default" size="sm" leftSection={<IconPlus size={14} />} disabled={!name.trim()} onClick={add}>Add place</Button>
        </Group>
      </Stack>
    </Input.Wrapper>
  );
}

function ListField({ spec, value, onChange, servers }: {
  spec: FieldSpec; value: Config[]; onChange: (v: unknown) => void; servers: string[];
}) {
  const fields = (spec.fields ?? []).filter((f) => f.line !== 2);
  const second = (spec.fields ?? []).filter((f) => f.line === 2);
  const cell = (f: FieldSpec, row: Config, i: number) => (
    <div key={f.key} style={{ flex: f.wide ? 3 : f.type === "number" ? "0 0 96px" : 1, minWidth: 0 }}>
      <Text size="xs" c="dimmed" mb={2}>{f.label}</Text>
      <Field bare spec={f} value={row[f.key]} servers={servers} onChange={(v) => update(i, { ...row, [f.key]: v })} />
    </div>
  );
  const update = (i: number, row: Config) => onChange(value.map((r, j) => (j === i ? row : r)));
  const move = (i: number, d: number) => {
    const j = i + d;
    if (j < 0 || j >= value.length) return;
    const next = [...value];
    [next[i], next[j]] = [next[j], next[i]];
    onChange(next);
  };
  return (
    <Input.Wrapper label={spec.label} description={spec.help}>
      <Stack gap={8} mt={6}>
        {value.map((row, i) => (
          <div key={i} className="list-row">
            <Group gap="xs" align="flex-end" wrap="nowrap">
              {fields.map((f) => cell(f, row, i))}
              <Group gap={0} wrap="nowrap">
                <ActionIcon variant="subtle" color="pencil" aria-label="Move up" disabled={i === 0} onClick={() => move(i, -1)}><IconArrowUp size={15} /></ActionIcon>
                <ActionIcon variant="subtle" color="pencil" aria-label="Move down" disabled={i === value.length - 1} onClick={() => move(i, 1)}><IconArrowDown size={15} /></ActionIcon>
                <ActionIcon variant="subtle" color="proof" aria-label="Remove" onClick={() => onChange(value.filter((_, j) => j !== i))}><IconTrash size={15} /></ActionIcon>
              </Group>
            </Group>
            {second.length > 0 && (
              <Group gap="xs" align="flex-end" wrap="nowrap" mt={6} pr={84}>{second.map((f) => cell(f, row, i))}</Group>
            )}
          </div>
        ))}
        <Button variant="default" size="sm" w="fit-content" leftSection={<IconPlus size={14} />} onClick={() => onChange([...value, {}])}>
          {spec.add_label ?? "Add"}
        </Button>
      </Stack>
    </Input.Wrapper>
  );
}

type TeamInfo = { name: string; abbreviation: string; logo: string };

function Teams({ label, value, onChange }: { label: string; value: { league: string; team: string }[]; onChange: (v: unknown) => void }) {
  const [leagues, setLeagues] = useState<{ id: string; name: string }[]>([]);
  const [league, setLeague] = useState("nfl");
  const [teams, setTeams] = useState<Record<string, TeamInfo[]>>({});
  const [q, setQ] = useState("");

  useEffect(() => {
    api<{ leagues: { id: string; name: string }[] }>("/sports/leagues").then((r) => setLeagues(r.leagues)).catch(() => {});
  }, []);
  const needed = useMemo(() => [...new Set([league, ...value.map((t) => t.league)])], [league, value]);
  useEffect(() => {
    needed.filter((l) => !teams[l]).forEach((l) =>
      api<{ teams: TeamInfo[] }>(`/sports/teams?league=${l}`)
        .then((r) => setTeams((t) => ({ ...t, [l]: r.teams })))
        .catch(() => setTeams((t) => ({ ...t, [l]: [] }))));
  }, [needed, teams]);

  const find = (l: string, n: string) => teams[l]?.find((t) => t.name === n || t.abbreviation === n);
  const chosen = new Set(value.map((t) => `${t.league}:${t.team}`));
  const leagueName = (id: string) => leagues.find((l) => l.id === id)?.name ?? id.toUpperCase();
  const matches = (teams[league] ?? []).filter((t) => !q || `${t.name} ${t.abbreviation}`.toLowerCase().includes(q.toLowerCase()));

  return (
    <Input.Wrapper label={label} description="Scores, next games and TV for these teams, plus headlines from their leagues.">
      <Stack gap="sm" mt={8}>
        {value.length > 0 ? (
          <Group gap="xs">
            {value.map((t) => {
              const info = find(t.league, t.team);
              return (
                <div key={`${t.league}:${t.team}`} className="team-chip">
                  <Group gap={8} wrap="nowrap">
                    <Avatar src={info?.logo} size={28} radius="xl" alt="" style={{ background: "var(--leaf)" }}>{t.team.slice(0, 2)}</Avatar>
                    <div>
                      <Text size="sm" fw={600} lh={1.1}>{t.team}</Text>
                      <Text size="xs" c="dimmed" lh={1.1}>{leagueName(t.league)}</Text>
                    </div>
                    <ActionIcon variant="subtle" color="pencil" size="sm" aria-label={`Remove ${t.team}`}
                                onClick={() => onChange(value.filter((x) => x !== t))}><IconX size={14} /></ActionIcon>
                  </Group>
                </div>
              );
            })}
          </Group>
        ) : <Text size="sm" c="dimmed">No teams yet. Pick a league and add some.</Text>}
        <Group gap="xs" wrap="nowrap">
          <Select w={{ base: 130, xs: 200 }} data={leagues.map((l) => ({ value: l.id, label: l.name }))} value={league} allowDeselect={false}
                  onChange={(v) => (setLeague(v ?? "nfl"), setQ(""))} aria-label="League" />
          <TextInput style={{ flex: 1 }} placeholder={`Search ${leagueName(league)} teams`} value={q} onChange={(e) => setQ(e.currentTarget.value)} />
        </Group>
        <ScrollArea.Autosize mah={230} type="auto">
          <SimpleGrid cols={{ base: 1, xs: 2, md: 3 }} spacing={4} verticalSpacing={4}>
            {!teams[league] && <Text size="sm" c="dimmed">Loading teams…</Text>}
            {matches.map((t) => {
              const on = chosen.has(`${league}:${t.name}`);
              return (
                <UnstyledButton key={t.name} disabled={on} onClick={() => onChange([...value, { league, team: t.name }])}
                                style={{ opacity: on ? 0.4 : 1 }} className="team-opt">
                  <Group gap={8} wrap="nowrap">
                    <Avatar src={t.logo} size={22} radius="xs" alt="">{t.abbreviation}</Avatar>
                    <Text size="sm" truncate>{t.name}</Text>
                  </Group>
                </UnstyledButton>
              );
            })}
          </SimpleGrid>
        </ScrollArea.Autosize>
      </Stack>
    </Input.Wrapper>
  );
}
