import { useMemo, useState } from "react";
import { Combobox, Group, InputBase, Loader, ScrollArea, Text, useCombobox } from "@mantine/core";
import { IconCheck, IconSelector } from "@tabler/icons-react";
import type { ModelTest } from "../api";

export function ModelStatus({ test, testing }: { test?: ModelTest; testing?: boolean }) {
  if (testing) return <Loader size={12} />;
  if (!test) return null;
  const [tone, label] = !test.ok ? ["bad", "Error"] : test.tool_calling ? ["ok", "Calls tools"] : ["look", "No tools"];
  return (
    <Group gap={6} wrap="nowrap" title={test.ok ? `${test.latency_ms} ms` : undefined} style={{ flex: "none" }}>
      <span className="dot" data-tone={tone} />
      <Text size="xs" c="dimmed">{label}</Text>
    </Group>
  );
}

/** Searchable model picker grouped by provider. Picking an untested model tests it. */
export function ModelSelect(props: {
  label?: string;
  description?: string;
  value: string;
  onChange: (id: string) => void;
  models: string[];
  tests: Record<string, ModelTest>;
  testing: Set<string>;
  onTest: (id: string) => void;
  /** First option, e.g. "Same as default (x)". Choosing it calls onChange(""). */
  defaultLabel?: string;
}) {
  const combobox = useCombobox({ onDropdownClose: () => (combobox.resetSelectedOption(), setSearch("")) });
  const [search, setSearch] = useState("");

  const groups = useMemo(() => {
    const words = search.toLowerCase().split(/\s+/).filter(Boolean);
    const g = new Map<string, string[]>();
    props.models
      .filter((m) => words.every((w) => m.toLowerCase().includes(w)))
      .forEach((m) => {
        const provider = m.includes("/") ? m.split("/")[0] : "other";
        g.set(provider, [...(g.get(provider) ?? []), m]);
      });
    return [...g.entries()];
  }, [search, props.models]);

  const pick = (id: string) => {
    props.onChange(id);
    combobox.closeDropdown();
    if (id && !props.tests[id] && !props.testing.has(id)) props.onTest(id);
  };

  const custom = search.trim() && !props.models.includes(search.trim()) ? search.trim() : "";
  const current = props.value;
  const t = current ? props.tests[current] : undefined;

  return (
    <div>
      <Combobox store={combobox} onOptionSubmit={pick} withinPortal>
        <Combobox.Target>
          <InputBase
            component="button"
            type="button"
            pointer
            label={props.label}
            description={props.description}
            rightSection={<IconSelector size={16} stroke={1.5} />}
            rightSectionPointerEvents="none"
            onClick={() => combobox.toggleDropdown()}
            styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)", fontSize: 13 } }}
          >
            <Group gap={8} wrap="nowrap" justify="space-between">
              <Text size="sm" ff="monospace" truncate c={current ? undefined : "dimmed"}>
                {current || props.defaultLabel || "Choose a model"}
              </Text>
              {current && <ModelStatus test={t} testing={props.testing.has(current)} />}
            </Group>
          </InputBase>
        </Combobox.Target>
        <Combobox.Dropdown>
          <Combobox.Search
            value={search}
            onChange={(e) => setSearch(e.currentTarget.value)}
            placeholder={`Search ${props.models.length} models or type a model ID`}
          />
          <Combobox.Options>
            <ScrollArea.Autosize mah={320} type="scroll">
              {props.defaultLabel && !search && (
                <Combobox.Option value="" active={!current}>
                  <Group gap={6}>{!current && <IconCheck size={14} />}<Text size="sm">{props.defaultLabel}</Text></Group>
                </Combobox.Option>
              )}
              {groups.map(([provider, ms]) => (
                <Combobox.Group key={provider} label={provider}>
                  {ms.map((m) => (
                    <Combobox.Option key={m} value={m} active={m === current}>
                      <Group justify="space-between" wrap="nowrap" gap={8}>
                        <Group gap={6} wrap="nowrap">
                          {m === current ? <IconCheck size={14} /> : <span style={{ width: 14 }} />}
                          <Text size="sm" ff="monospace" truncate>{m.includes("/") ? m.slice(m.indexOf("/") + 1) : m}</Text>
                        </Group>
                        <ModelStatus test={props.tests[m]} testing={props.testing.has(m)} />
                      </Group>
                    </Combobox.Option>
                  ))}
                </Combobox.Group>
              ))}
              {custom && <Combobox.Option value={custom}><Text size="sm">Use “{custom}”</Text></Combobox.Option>}
              {!groups.length && !custom && <Combobox.Empty>No models match.</Combobox.Empty>}
            </ScrollArea.Autosize>
          </Combobox.Options>
          <Combobox.Footer>
            <Text size="xs" c="dimmed">Picking a model checks that it can call tools.</Text>
          </Combobox.Footer>
        </Combobox.Dropdown>
      </Combobox>
      {t && !t.ok && <Text size="xs" c="proof" mt={4}>Last check failed: {t.error}</Text>}
      {t?.ok && !t.tool_calling && (
        <Text size="xs" c="dimmed" mt={4}>This model answered but didn't call the test tool, so it can't use your sources.</Text>
      )}
    </div>
  );
}
