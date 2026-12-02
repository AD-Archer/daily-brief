import { useContext } from "react";
import { Button, Divider, Group, NumberInput, Paper, SimpleGrid, Stack, Text, Textarea, Title } from "@mantine/core";
import { IconRefresh } from "@tabler/icons-react";
import { setIn } from "../api";
import { EnvContext, EnvField } from "../ui/EnvField";
import { ModelSelect } from "../ui/ModelSelect";
import type { SettingsApi, Shared } from "../App";

const ROLES: Record<string, { title: string; hint: string }> = {
  reporter: { title: "Reporters", hint: "Research and write the AI sections. Worth a strong model." },
  editor: { title: "Front-page editor", hint: "Writes the headline and Today at a glance. One short call a day." },
  designer: { title: "Designer and Ask", hint: "Builds sections from a sentence and runs the Ask chat. Needs reliable tool use." },
  utility: { title: "Small jobs", hint: "History notes and the weekly travel scan. A fast, cheap model is plenty." },
};

export default function ModelsView({ s, shared, roles }: { s: SettingsApi; shared: Shared; roles: Record<string, string> }) {
  const llm = s.draft.llm || {};
  const set = (key: string, v: unknown) => s.update((c) => setIn(c, ["llm", key], v));
  const { setEnv } = useContext(EnvContext);
  const pickDefault = (id: string) => {
    const m = String(llm.model ?? "").match(/^\$\{([A-Za-z0-9_]+)(?::-[^}]*)?\}$/);
    if (m) setEnv(m[1], id);
    else set("model", id);
  };
  const common = { models: shared.models, tests: shared.tests, testing: shared.testing, onTest: shared.testModel };

  return (
    <Stack maw={820} gap="lg">
      <Group justify="space-between" align="flex-end">
        <div>
          <Title order={1}>Models</Title>
          <Text c="dimmed" mt={6} className="measure">
            Strong models where the writing matters, a cheap one for chores. Pages and single sections can choose their own
            in Paper. Weather, Phantom, News and Sports use no model at all.
          </Text>
        </div>
        <Button variant="default" leftSection={<IconRefresh size={15} />} onClick={() => shared.reloadModels()}>Reload model list</Button>
      </Group>

      <Paper withBorder radius="md" p="lg" style={{ background: "var(--sheet)" }}>
        <Stack>
          <ModelSelect label="Default model" description="Used by every job below that doesn't name its own. It must be able to call tools."
                       value={shared.defaultModel} onChange={pickDefault} {...common} />
          <Divider color="var(--rule)" />
          {Object.keys(roles).map((role) => (
            <ModelSelect key={role} label={ROLES[role]?.title ?? role} description={ROLES[role]?.hint ?? roles[role]}
                         value={String(llm.roles?.[role] ?? "")}
                         onChange={(id) => s.update((c) => setIn(c, ["llm", "roles", role], id || undefined))}
                         defaultLabel={`Same as default (${shared.defaultModel || "not set"})`} {...common} />
          ))}
          {shared.modelsError && <Text size="sm" c="proof.6">Couldn't list models: {shared.modelsError}. You can still type a model ID.</Text>}
        </Stack>
      </Paper>

      <Paper withBorder radius="md" p="lg" style={{ background: "var(--sheet)" }}>
        <Stack>
          <Title order={3}>Writing</Title>
          <Textarea label="Instructions for the whole paper" description="Every AI section reads these. Sections can add their own."
                    autosize minRows={3} value={llm.instructions ?? ""} onChange={(e) => set("instructions", e.currentTarget.value)} />
          <SimpleGrid cols={{ base: 1, sm: 2 }}>
            <NumberInput label="Temperature" description="Blank uses the model's default. Models that refuse it are retried without."
                         min={0} max={2} step={0.1} decimalScale={2} value={llm.temperature ?? ""} onChange={(v) => set("temperature", v === "" ? undefined : Number(v))} />
            <NumberInput label="AI sections at once" description="How many sections research in parallel."
                         min={1} max={10} value={llm.concurrency ?? ""} placeholder="3" onChange={(v) => set("concurrency", v === "" ? undefined : Number(v))} />
          </SimpleGrid>
        </Stack>
      </Paper>

      <Paper withBorder radius="md" p="lg" style={{ background: "var(--sheet)" }}>
        <Stack>
          <Title order={3}>Endpoint</Title>
          <Text size="sm" c="dimmed">Any OpenAI-compatible API: LiteLLM, OpenAI, OpenRouter, Ollama, vLLM.</Text>
          <SimpleGrid cols={{ base: 1, sm: 2 }}>
            <EnvField label="Base URL" mono value={llm.base_url} onChange={(v) => set("base_url", v)} placeholder="https://example.com/v1" />
            <EnvField label="API key" mono value={llm.api_key} onChange={(v) => set("api_key", v)} />
          </SimpleGrid>
        </Stack>
      </Paper>
      <Text size="xs" c="dimmed">{s.saveState === "saving" ? "Saving" : s.saveState === "saved" ? "All changes saved" : ""}</Text>
    </Stack>
  );
}
