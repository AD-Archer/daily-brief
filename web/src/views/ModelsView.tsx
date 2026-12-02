import { useContext } from "react";
import { Button, Group, NumberInput, SimpleGrid, Stack, TagsInput, Text, Textarea, Title } from "@mantine/core";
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

const FALLBACK_LABEL: Record<string, string> = {
  reporter: "For reporters",
  editor: "For the front-page editor",
  designer: "For the designer and Ask",
  utility: "For small jobs",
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
    <div className="page" style={{ maxWidth: 960 }}>
      <Group className="page-head" justify="space-between" align="flex-end" gap="md">
        <div>
          <Title order={1}>Models</Title>
          <Text c="dimmed" mt={6} className="measure">
            Strong models where the writing matters, a cheap one for chores. Pages and single sections can choose their own
            in Paper. Weather, Phantom, News and Sports use no model at all.
          </Text>
        </div>
        <Button variant="default" leftSection={<IconRefresh size={15} />} onClick={() => shared.reloadModels()}>Reload model list</Button>
      </Group>

      <div className="leaf">
        <section className="group">
          <div>
            <h2 className="group-title">Who writes what</h2>
            <p className="group-note">Picking a model checks that it can call tools, which every AI job needs.</p>
          </div>
          <Stack gap="lg">
            <ModelSelect label="Default model" description="Used by every job below that doesn't name its own. It must be able to call tools."
                         value={shared.defaultModel} onChange={pickDefault} {...common} />
            {Object.keys(roles).map((role) => (
              <ModelSelect key={role} label={ROLES[role]?.title ?? role} description={ROLES[role]?.hint ?? roles[role]}
                           value={String(llm.roles?.[role] ?? "")}
                           onChange={(id) => s.update((c) => setIn(c, ["llm", "roles", role], id || undefined))}
                           defaultLabel={`Same as default (${shared.defaultModel || "not set"})`} {...common} />
            ))}
            {shared.modelsError && <Text size="sm" c="proof">Couldn't list models: {shared.modelsError}. You can still type a model ID.</Text>}
          </Stack>
        </section>

        <section className="group">
          <div>
            <h2 className="group-title">Backup models</h2>
            <p className="group-note">
              Tried in order when a job's model fails or times out. A model that fails is skipped for a while, so one dead
              model doesn't slow every section.
            </p>
          </div>
          <Stack gap="lg">
            {[...Object.keys(roles), "default"].map((role) => {
              const raw = llm.fallbacks?.[role];
              const list: string[] = Array.isArray(raw) ? raw.map(String) : typeof raw === "string" ? raw.split(",").map((x) => x.trim()).filter(Boolean) : [];
              return (
                <TagsInput
                  key={role}
                  label={role === "default" ? "Then, for every job" : FALLBACK_LABEL[role] ?? `For ${role}`}
                  description={role === "default" ? "Tried after a job's own list." : undefined}
                  placeholder={list.length ? "" : role === "reporter" || role === "designer" ? "None: models that passed the tool check" : "None"}
                  data={shared.models} value={list} acceptValueOnBlur clearable
                  styles={{ pill: { fontFamily: "var(--mantine-font-family-monospace)", fontSize: 12 } }}
                  onChange={(v) => s.update((c) => setIn(c, ["llm", "fallbacks", role], v.length ? v : undefined))}
                />
              );
            })}
            <Text size="xs" c="dimmed" className="measure">
              With no list, reporters and the designer fall back to models that passed the tool check here, fastest first.
              Turn on model failover alerts in Operations to hear when it happens.
            </Text>
          </Stack>
        </section>

        <section className="group">
          <div>
            <h2 className="group-title">Writing</h2>
            <p className="group-note">House style for every AI section.</p>
          </div>
          <Stack gap="md">
            <Textarea className="brief" label="Instructions for the whole paper" description="Every AI section reads these. Sections can add their own."
                      autosize minRows={3} value={llm.instructions ?? ""} onChange={(e) => set("instructions", e.currentTarget.value)} />
            <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
              <NumberInput label="Temperature" description="Blank uses the model's default. Models that refuse it are retried without."
                           min={0} max={2} step={0.1} decimalScale={2} value={llm.temperature ?? ""} onChange={(v) => set("temperature", v === "" ? undefined : Number(v))} />
              <NumberInput label="AI sections at once" description="How many sections research in parallel."
                           min={1} max={10} value={llm.concurrency ?? ""} placeholder="3" onChange={(v) => set("concurrency", v === "" ? undefined : Number(v))} />
            </SimpleGrid>
          </Stack>
        </section>

        <section className="group">
          <div>
            <h2 className="group-title">Endpoint</h2>
            <p className="group-note">Any OpenAI-compatible API: LiteLLM, OpenAI, OpenRouter, Ollama, vLLM.</p>
          </div>
          <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
            <EnvField label="Base URL" mono value={llm.base_url} onChange={(v) => set("base_url", v)} placeholder="https://example.com/v1" />
            <EnvField label="API key" mono value={llm.api_key} onChange={(v) => set("api_key", v)} />
          </SimpleGrid>
        </section>
      </div>
      <Text size="xs" c="dimmed" mt="md" aria-live="polite">
        {s.saveState === "saving" ? "Saving" : s.saveState === "saved" ? "All changes saved" : ""}
      </Text>
    </div>
  );
}
