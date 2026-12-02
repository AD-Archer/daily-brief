import { useCallback, useEffect, useMemo, useState } from "react";
import yaml from "js-yaml";
import {
  Accordion, ActionIcon, Alert, AppShell, Badge, Box, Button, Checkbox, Chip, Divider, Group, Loader, Menu, Modal, NavLink,
  NumberInput, ScrollArea, SegmentedControl, Select, SimpleGrid, Stack, Switch, Text, Textarea, TextInput, Title,
  Tooltip, Paper as Sheet,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconCopy, IconDots, IconFileText, IconHistory, IconPencil, IconPlayerPlay, IconPlus, IconSettings, IconTrash,
  IconArrowsMove, IconEye, IconEyeOff, IconWand, IconArrowUp, IconArrowDown,
} from "@tabler/icons-react";
import { api, slugify, type DesignerDraft, type EditionInfo, type Idea, type PaperPage, type Section, type SectionMeta } from "../api";
import type { BuildApi, Shared } from "../App";
import { ModelSelect } from "../ui/ModelSelect";
import { ToolsBySource } from "../ui/ToolsBySource";
import { OptionsForm } from "../ui/OptionsForm";

const WEEKDAYS = [["mon", "Mon"], ["tue", "Tue"], ["wed", "Wed"], ["thu", "Thu"], ["fri", "Fri"], ["sat", "Sat"], ["sun", "Sun"]];

type Form = Section & {
  original: string | null;
  newPage?: PaperPage | null;
  draftNote?: { explanation: string; warnings: string[] };
};

const clean = (m: SectionMeta) => Object.fromEntries(Object.entries(m).filter(([, v]) => v !== undefined)) as SectionMeta;
const parseYaml = (t: string) => {
  try {
    return (yaml.load(t || "") as Record<string, unknown>) || {};
  } catch {
    return {};
  }
};

export default function PaperView({ build, shared, previewKey, editions, openHistory, selected, onSelect }: {
  build: BuildApi;
  shared: Shared;
  previewKey: number;
  editions: EditionInfo[];
  openHistory: (path: string) => void;
  selected: string | null;
  onSelect: (slug: string) => void;
}) {
  const [sections, setSections] = useState<Section[]>([]);
  const [form, setForm] = useState<Form | null>(null);
  const [saveState, setSaveState] = useState<"" | "saving" | "saved" | "error">("");
  const [designer, setDesigner] = useState<null | "new" | "edit">(null);
  const [pageDialog, setPageDialog] = useState<PaperPage | "new" | null>(null);
  const [renaming, setRenaming] = useState<Section | null>(null);

  const load = useCallback(async (pick?: string | null) => {
    const r = await api<{ sections: Section[] }>("/sections");
    setSections(r.sections);
    const s = r.sections.find((x) => x.slug === pick) ?? r.sections[0];
    setForm(s ? { ...s, original: s.slug } : null);
  }, []);

  useEffect(() => {
    load(selected);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load, shared.sectionsVersion]);

  useEffect(() => {
    if (form?.original) onSelect(form.original);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [form?.original]);

  const original = sections.find((s) => s.slug === form?.original);
  const dirty = !!form && (!original || form.slug !== original.slug || form.prompt !== original.prompt
    || JSON.stringify(form.options ?? {}) !== JSON.stringify(original.options ?? {})
    || JSON.stringify(form.meta) !== JSON.stringify(original.meta));

  const setMeta = (patch: Partial<SectionMeta>) => form && setForm({ ...form, meta: clean({ ...form.meta, ...patch }) });

  async function save(f: Form): Promise<boolean> {
    setSaveState("saving");
    try {
      if (f.newPage && !shared.pages.some((p) => p.id === f.newPage!.id)) await shared.savePages([...shared.pages, f.newPage]);
      const r = await api<{ sections: Section[] }>(`/sections/${f.slug}`, {
        method: "PUT",
        body: { meta: f.meta, prompt: f.prompt, options: f.meta.generator ? f.options : {}, rename_from: f.original },
      });
      setSections(r.sections);
      setForm((cur) => (cur && cur.slug === f.slug ? { ...cur, original: f.slug, newPage: null, draftNote: undefined } : cur));
      setSaveState("saved");
      return true;
    } catch (e) {
      setSaveState("error");
      notifications.show({ color: "proof", title: "Not saved", message: String(e) });
      return false;
    }
  }

  // Autosave 800 ms after the last change. An AI draft waits for Keep or Discard.
  useEffect(() => {
    if (!form || !dirty || form.draftNote) return;
    const t = window.setTimeout(() => save(form), 800);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [form, dirty]);

  const okToLeave = () => !form?.draftNote || confirm("Discard the AI draft?");
  const firstPage = shared.pages[0]?.id;
  const pageOf = (s: Section) => (shared.pages.some((p) => p.id === s.meta.page) ? s.meta.page : firstPage);
  const uniqueSlug = (base: string, except?: string) => {
    let slug = base;
    for (let i = 2; sections.some((s) => s.slug === slug && s.slug !== except); i++) slug = `${base}-${i}`;
    return slug;
  };

  function newBlank(pageId = firstPage) {
    if (!okToLeave()) return;
    const inPage = sections.filter((s) => pageOf(s) === pageId);
    const order = Math.max(0, ...(inPage.length ? inPage : sections).map((s) => Number(s.meta.order ?? 50))) + 5;
    setForm({
      slug: uniqueSlug(`${order}-new-section`), original: null, prompt: "", options: {}, options_yaml: "",
      meta: { title: "New section", page: pageId, order, servers: ["builtin"], max_cards: 4 },
    });
  }

  async function patch(s: Section, p: Partial<SectionMeta>) {
    await api(`/sections/${s.slug}`, { method: "PUT", body: { meta: clean({ ...s.meta, ...p }), prompt: s.prompt, options: s.options } });
    await load(form?.original ?? s.slug);
  }
  async function duplicate(s: Section) {
    const title = `${s.meta.title || s.slug} (copy)`;
    const slug = uniqueSlug(`${s.meta.order ?? 50}-${slugify(title)}`);
    await api(`/sections/${slug}`, { method: "PUT", body: { meta: { ...s.meta, title }, prompt: s.prompt, options: s.options } });
    await load(slug);
  }
  async function remove(s: Section) {
    if (!confirm(`Delete “${s.meta.title || s.slug}”? You can bring it back from History.`)) return;
    await api(`/sections/${s.slug}`, { method: "DELETE" });
    await load(form?.original === s.slug ? undefined : form?.original);
  }
  async function rename(s: Section, title: string) {
    const slug = uniqueSlug(`${s.meta.order ?? 50}-${slugify(title) || "section"}`, s.slug);
    await api(`/sections/${slug}`, { method: "PUT", body: { meta: { ...s.meta, title }, prompt: s.prompt, options: s.options, rename_from: s.slug } });
    await load(slug);
  }
  async function movePage(p: PaperPage, d: number) {
    const i = shared.pages.findIndex((x) => x.id === p.id);
    const j = i + d;
    if (j < 0 || j >= shared.pages.length) return;
    const next = [...shared.pages];
    [next[i], next[j]] = [next[j], next[i]];
    await shared.savePages(next);
  }
  async function deletePage(p: PaperPage) {
    if (shared.pages.length <= 1) return;
    const n = sections.filter((s) => pageOf(s) === p.id).length;
    const to = shared.pages.find((x) => x.id !== p.id)?.title;
    if (!confirm(`Delete the page “${p.title}”?${n ? ` Its ${n} section${n > 1 ? "s" : ""} move to ${to}.` : ""}`)) return;
    await shared.savePages(shared.pages.filter((x) => x.id !== p.id));
    await load(form?.original);
  }

  function applyDraft(d: DesignerDraft) {
    const existing = d.edit ? sections.find((s) => s.slug === d.edit) : undefined;
    setForm({ ...d.section, options: parseYaml(d.section.options_yaml), original: existing ? existing.slug : null,
              newPage: d.new_page, draftNote: { explanation: d.explanation, warnings: d.warnings } });
    setDesigner(null);
  }

  async function addMany(drafts: DesignerDraft[]) {
    try {
      const pages = [...shared.pages];
      for (const d of drafts) if (d.new_page && !pages.some((p) => p.id === d.new_page!.id)) pages.push(d.new_page);
      if (pages.length !== shared.pages.length) await shared.savePages(pages);
      for (const d of drafts) {
        await api(`/sections/${d.section.slug}`, {
          method: "PUT",
          body: { meta: d.section.meta, prompt: d.section.prompt, options: d.section.meta.generator ? parseYaml(d.section.options_yaml) : {} },
        });
      }
      await load(drafts[0]?.section.slug);
      setDesigner(null);
      notifications.show({ title: `Added ${drafts.length} section${drafts.length === 1 ? "" : "s"}`, message: "Run them to see them in the proof, or undo from History." });
    } catch (e) {
      notifications.show({ color: "proof", title: "Some sections weren't added", message: String(e) });
    }
  }

  const latest = editions[0]?.date;
  const anchor = slugify(form?.meta.title || "");
  const gen = shared.generators.find((g) => g.name === form?.meta.generator);
  const running = !!build.state?.running;
  const runningThis = running && !!form && !!build.state?.only?.includes(form.slug);
  const pagesForSelect = form?.newPage && !shared.pages.some((p) => p.id === form.newPage!.id) ? [...shared.pages, form.newPage] : shared.pages;
  const defaults = useMemo(() => (gen ? parseYaml(gen.default_options_yaml) : {}), [gen]);
  const pageModel = shared.pages.find((x) => x.id === (form?.meta.page || firstPage))?.model;

  return (
    <>
      {/* ---------------- folio: the paper's pages and sections, in reading order ---------------- */}
      <AppShell.Navbar style={{ background: "var(--paper)", borderColor: "var(--rule)" }}>
        <AppShell.Section p="md" pb="xs">
          <Stack gap={6}>
            <Button fullWidth leftSection={<IconWand size={15} />} onClick={() => okToLeave() && setDesigner("new")}>Design a section with AI</Button>
            <Button fullWidth size="xs" variant="subtle" color="graphite" leftSection={<IconPlus size={14} />} onClick={() => newBlank()}>Start from a blank section</Button>
          </Stack>
        </AppShell.Section>
        <AppShell.Section grow component={ScrollArea} px="xs" pb="md">
          {shared.pages.map((p, pi) => (
            <Box key={p.id} mt="sm">
              <Group justify="space-between" px="xs" py={4} wrap="nowrap" style={{ borderBottom: "1px solid var(--rule)" }}>
                <Text className="folio-page" truncate>{p.title}</Text>
                <Group gap={4} wrap="nowrap">
                  {p.model && <Tooltip label={`AI sections here use ${p.model}`}><Badge size="xs" color="graphite" variant="outline" tt="none">own model</Badge></Tooltip>}
                  <Menu position="bottom-end" withinPortal>
                    <Menu.Target><ActionIcon variant="subtle" color="graphite" size="sm" aria-label={`${p.title} page actions`}><IconDots size={16} /></ActionIcon></Menu.Target>
                    <Menu.Dropdown>
                      <Menu.Item leftSection={<IconSettings size={14} />} onClick={() => setPageDialog(p)}>Page settings</Menu.Item>
                      <Menu.Item leftSection={<IconPlus size={14} />} onClick={() => newBlank(p.id)}>Add a section here</Menu.Item>
                      <Menu.Item leftSection={<IconArrowUp size={14} />} disabled={pi === 0} onClick={() => movePage(p, -1)}>Move page up</Menu.Item>
                      <Menu.Item leftSection={<IconArrowDown size={14} />} disabled={pi === shared.pages.length - 1} onClick={() => movePage(p, 1)}>Move page down</Menu.Item>
                      <Menu.Divider />
                      <Menu.Item color="proof" leftSection={<IconTrash size={14} />} disabled={shared.pages.length <= 1} onClick={() => deletePage(p)}>Delete page</Menu.Item>
                    </Menu.Dropdown>
                  </Menu>
                </Group>
              </Group>
              {sections.filter((s) => pageOf(s) === p.id).map((s) => (
                <Group key={s.slug} gap={0} wrap="nowrap" className="folio-row">
                  <NavLink
                    className="folio-item"
                    active={form?.original === s.slug}
                    variant="subtle"
                    color="ink"
                    data-off={s.meta.enabled === false || undefined}
                    label={s.meta.title || s.slug}
                    description={s.meta.generator ? "No AI" : s.meta.weekdays?.length ? `AI, ${s.meta.weekdays.join(" ")}` : "AI"}
                    onClick={() => form?.original !== s.slug && okToLeave() && setForm({ ...s, original: s.slug })}
                    styles={{ label: { fontWeight: 500 }, description: { fontSize: 11 } }}
                  />
                  <Menu position="bottom-end" withinPortal>
                    <Menu.Target><ActionIcon variant="subtle" color="graphite" size="sm" mr={4} aria-label={`${s.meta.title} actions`}><IconDots size={15} /></ActionIcon></Menu.Target>
                    <Menu.Dropdown>
                      <Menu.Item leftSection={<IconPencil size={14} />} onClick={() => setRenaming(s)}>Rename</Menu.Item>
                      <Menu.Item leftSection={<IconCopy size={14} />} onClick={() => duplicate(s)}>Duplicate</Menu.Item>
                      <Menu.Item leftSection={<IconHistory size={14} />} onClick={() => openHistory(`sections/${s.slug}.md`)}>History</Menu.Item>
                      <Menu.Label>Move to</Menu.Label>
                      {shared.pages.filter((x) => x.id !== pageOf(s)).map((x) => (
                        <Menu.Item key={x.id} leftSection={<IconArrowsMove size={14} />} onClick={() => patch(s, { page: x.id })}>{x.title}</Menu.Item>
                      ))}
                      <Menu.Divider />
                      <Menu.Item leftSection={s.meta.enabled === false ? <IconEye size={14} /> : <IconEyeOff size={14} />}
                                 onClick={() => patch(s, { enabled: s.meta.enabled === false ? undefined : false })}>
                        {s.meta.enabled === false ? "Turn on" : "Turn off"}
                      </Menu.Item>
                      <Menu.Divider />
                      <Menu.Item color="proof" leftSection={<IconTrash size={14} />} onClick={() => remove(s)}>Delete</Menu.Item>
                    </Menu.Dropdown>
                  </Menu>
                </Group>
              ))}
              {form && !form.original && (form.meta.page || firstPage) === p.id && (
                <NavLink className="folio-item needs-review" active variant="subtle" color="ink" label={form.meta.title || "New section"} description="Not saved yet" />
              )}
            </Box>
          ))}
          <Button variant="subtle" color="graphite" size="xs" fullWidth mt="md" leftSection={<IconPlus size={14} />} onClick={() => setPageDialog("new")}>
            Add a page
          </Button>
        </AppShell.Section>
      </AppShell.Navbar>

      {/* ---------------- the section ---------------- */}
      <AppShell.Main>
        {!form ? (
          <Stack align="flex-start" maw={520} mt="xl">
            <Title order={2}>Your paper has no sections yet</Title>
            <Text c="dimmed">Describe one and let the designer build it, or start from a blank section.</Text>
            <Group><Button leftSection={<IconWand size={16} />} onClick={() => setDesigner("new")}>Design with AI</Button>
              <Button variant="default" onClick={() => newBlank()}>Blank section</Button></Group>
          </Stack>
        ) : (
          <Stack gap="lg" maw={820}>
            <Group justify="space-between" align="flex-start" wrap="nowrap">
              <TextInput
                variant="unstyled" aria-label="Section title" value={form.meta.title ?? ""} placeholder="Section title"
                onChange={(e) => setMeta({ title: e.currentTarget.value })}
                styles={{ input: { fontFamily: "Literata, Georgia, serif", fontSize: 30, fontWeight: 600, height: "auto", lineHeight: 1.2 } }}
                style={{ flex: 1 }}
              />
              <Group gap="xs" wrap="nowrap" mt={6}>
                <Text size="xs" c={saveState === "error" ? "proof.6" : "dimmed"} aria-live="polite" miw={64} ta="right">
                  {form.draftNote ? "Draft" : saveState === "saving" || dirty ? "Saving" : saveState === "error" ? "Not saved" : form.original ? "Saved" : ""}
                </Text>
                <Tooltip label="Describe a change and let AI make it"><ActionIcon variant="default" size="lg" aria-label="Edit with AI" onClick={() => setDesigner("edit")}><IconWand size={17} /></ActionIcon></Tooltip>
                {form.original && <Tooltip label="Earlier versions"><ActionIcon variant="default" size="lg" aria-label="History" onClick={() => openHistory(`sections/${form.original}.md`)}><IconHistory size={17} /></ActionIcon></Tooltip>}
                <Button leftSection={runningThis ? <Loader size={14} color="white" /> : <IconPlayerPlay size={15} />} disabled={running || !!form.draftNote}
                        onClick={async () => { if (dirty && !(await save(form))) return; build.start([form.slug]).catch((e) => notifications.show({ color: "proof", message: String(e) })); }}>
                  {runningThis ? "Running" : "Run section"}
                </Button>
              </Group>
            </Group>

            {form.draftNote && (
              <Alert className="needs-review" color="highlighter" variant="light" radius="sm" styles={{ message: { color: "var(--ink)" } }}
                     title={form.original ? "AI's proposed change" : "AI's draft"}>
                <Stack gap="xs">
                  <Text size="sm">{form.draftNote.explanation}</Text>
                  {form.draftNote.warnings.map((w) => <Text key={w} size="sm" c="proof.7">{w}</Text>)}
                  {form.newPage && <Text size="sm">Keeping it also adds the page “{form.newPage.title}”.</Text>}
                  <Group gap="xs">
                    <Button size="xs" onClick={() => save({ ...form, draftNote: undefined })}>Keep</Button>
                    <Button size="xs" variant="default" onClick={() => load(form.original)}>Discard</Button>
                  </Group>
                </Stack>
              </Alert>
            )}

            <SimpleGrid cols={{ base: 1, sm: 2 }}>
              <Select label="Page" allowDeselect={false} value={form.meta.page || firstPage}
                      data={pagesForSelect.map((p) => ({ value: p.id, label: p.title }))} onChange={(v) => v && setMeta({ page: v })} />
              <Select
                label="Written by" allowDeselect={false} value={form.meta.generator || ""}
                data={[{ value: "", label: "An AI agent (uses tokens)" }, ...shared.generators.map((g) => ({ value: g.name, label: `The ${g.name} generator (no AI)` }))]}
                onChange={(v) => {
                  const g = shared.generators.find((x) => x.name === v);
                  if (!g) setMeta({ generator: undefined, servers: form.meta.servers ?? ["builtin"] });
                  else setForm({ ...form, meta: clean({ ...form.meta, generator: g.name, servers: undefined, tools: undefined }),
                                 options: form.meta.generator === g.name ? form.options : parseYaml(g.default_options_yaml) });
                }}
              />
            </SimpleGrid>

            {gen ? (
              <>
                <Text size="sm" c="dimmed" className="measure">{gen.description}</Text>
                <OptionsForm schema={gen.schema} value={form.options ?? {}} defaults={defaults}
                             onChange={(options) => setForm({ ...form, options })}
                             servers={Object.keys(shared.catalog).filter((x) => x !== "builtin")} />
              </>
            ) : (
              <>
                <Textarea label="What to cover" description="The reporter's brief: what to look up, what matters, what to skip."
                          autosize minRows={5} maxRows={20} value={form.prompt}
                          onChange={(e) => setForm({ ...form, prompt: e.currentTarget.value })}
                          styles={{ input: { fontFamily: "Literata, Georgia, serif", fontSize: 15, lineHeight: 1.6 } }} />
                <Textarea label="Instructions for this section" description="Tone, length and priorities for this section only. They win over the paper-wide instructions."
                          autosize minRows={2} maxRows={8} placeholder="Only the three things I must act on. Skip anything automated."
                          value={form.meta.instructions ?? ""} onChange={(e) => setMeta({ instructions: e.currentTarget.value || undefined })} />
                <Box>
                  <Text fw={500} size="sm">Sources and tools</Text>
                  <Text size="xs" c="dimmed" mb={8}>Tick a source to use it. Pick tools from its list to limit the section to those; leave it empty for all.</Text>
                  <ToolsBySource catalog={shared.catalog} loading={shared.catalogLoading} servers={form.meta.servers}
                                 tools={form.meta.tools} onChange={({ servers, tools }) => setMeta({ servers, tools })} />
                </Box>
                <ModelSelect
                  label="Model" description="Which model writes this section."
                  value={form.meta.model ?? ""} onChange={(id) => setMeta({ model: id || undefined })}
                  models={shared.models} tests={shared.tests} testing={shared.testing} onTest={shared.testModel}
                  defaultLabel={`${pageModel ? "Same as its page" : "Same as reporters"} (${pageModel || shared.roleModel("reporter") || "not set"})`}
                />
                <SimpleGrid cols={{ base: 1, xs: 3 }}>
                  <NumberInput label="Cards at most" min={1} max={12} placeholder="4" value={form.meta.max_cards ?? ""} onChange={(v) => setMeta({ max_cards: v === "" ? undefined : Number(v) })} />
                  <NumberInput label="Photos at most" min={0} max={6} placeholder="2" value={form.meta.max_images ?? ""} onChange={(v) => setMeta({ max_images: v === "" ? undefined : Number(v) })} />
                  <NumberInput label="Research steps at most" min={1} max={40} placeholder="12" value={form.meta.max_steps ?? ""} onChange={(v) => setMeta({ max_steps: v === "" ? undefined : Number(v) })} />
                </SimpleGrid>
              </>
            )}

            <Divider color="var(--rule)" />
            <Group justify="space-between" align="flex-end">
              <Box>
                <Text fw={500} size="sm" mb={6}>Runs on</Text>
                <Chip.Group multiple value={form.meta.weekdays ?? []} onChange={(v) => setMeta({ weekdays: v.length ? v : undefined })}>
                  <Group gap={6}>{WEEKDAYS.map(([v, l]) => <Chip key={v} value={v} size="xs" variant="outline">{l}</Chip>)}</Group>
                </Chip.Group>
                <Text size="xs" c="dimmed" mt={4}>None picked means every day.</Text>
              </Box>
              <Switch label={form.meta.enabled === false ? "Off" : "In the paper"} checked={form.meta.enabled !== false}
                      onChange={(e) => setMeta({ enabled: e.currentTarget.checked ? undefined : false })} />
            </Group>
            <Accordion variant="default" chevronPosition="left">
              <Accordion.Item value="adv">
                <Accordion.Control><Text size="sm" c="dimmed">Position and file</Text></Accordion.Control>
                <Accordion.Panel>
                  <SimpleGrid cols={{ base: 1, sm: 2 }}>
                    <NumberInput label="Position on its page" description="Lower comes first." value={form.meta.order ?? ""} onChange={(v) => setMeta({ order: v === "" ? undefined : Number(v) })} />
                    <TextInput label="File" leftSection={<IconFileText size={14} />} description={`sections/${form.slug}.md`} value={form.slug}
                               onChange={(e) => setForm({ ...form, slug: e.currentTarget.value.toLowerCase().replace(/[^a-z0-9_-]/g, "-") })} />
                  </SimpleGrid>
                </Accordion.Panel>
              </Accordion.Item>
            </Accordion>
          </Stack>
        )}
      </AppShell.Main>

      {/* ---------------- the proof ---------------- */}
      <AppShell.Aside p="md" style={{ background: "var(--paper)", borderColor: "var(--rule)" }}>
        <Proof latest={latest} previewKey={previewKey} anchor={anchor} build={build} />
      </AppShell.Aside>

      <DesignerModal mode={designer} form={form} onClose={() => setDesigner(null)} onDraft={applyDraft} onAddMany={addMany} />
      <PageModal page={pageDialog} shared={shared} onClose={() => setPageDialog(null)} />
      <RenameModal section={renaming} onClose={() => setRenaming(null)} onRename={(s, t) => rename(s, t).then(() => setRenaming(null))} />
    </>
  );
}

function Proof({ latest, previewKey, anchor, build }: { latest?: string; previewKey: number; anchor: string; build: BuildApi }) {
  const [mode, setMode] = useState<"kindle" | "web">("kindle");
  const st = build.state;
  return (
    <Stack gap="sm" h="100%">
      <Group justify="space-between">
        <Text fw={600} size="sm">Proof{latest ? `, ${new Date(latest + "T12:00").toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric" })}` : ""}</Text>
        <SegmentedControl size="xs" value={mode} onChange={(v) => setMode(v as "kindle" | "web")}
                          data={[{ value: "kindle", label: "E-reader" }, { value: "web", label: "Web" }]} />
      </Group>
      {st?.only && (st.running || st.log.length > 0) && (
        <Sheet withBorder p="xs" radius="sm" mah={150} style={{ overflow: "auto" }}>
          <Text size="xs" ff="monospace" style={{ whiteSpace: "pre-wrap" }}>{st.log.slice(-8).join("\n") || "Starting"}</Text>
        </Sheet>
      )}
      {st?.error && !st.running && <Text size="xs" c="proof.6">{st.error}</Text>}
      {latest ? (
        <div className="proof-wrap">
          <div className={`proof ${mode === "web" ? "web" : ""}`}>
            <iframe key={`${latest}-${previewKey}-${anchor}-${mode}`} width={380} height={560} title="Proof of the paper"
                    src={`/editions/${latest}${mode === "kindle" ? ".kindle" : ""}.html?v=${previewKey}#${anchor}`} />
          </div>
        </div>
      ) : <Text size="sm" c="dimmed">Build the paper to see a proof here.</Text>}
    </Stack>
  );
}

function DesignerModal({ mode, form, onClose, onDraft, onAddMany }: {
  mode: null | "new" | "edit";
  form: Form | null;
  onClose: () => void;
  onDraft: (d: DesignerDraft) => void;
  onAddMany: (drafts: DesignerDraft[]) => Promise<void>;
}) {
  const [kind, setKind] = useState<"one" | "many" | "ideas">("one");
  const [request, setRequest] = useState("");
  const [count, setCount] = useState<number | string>(4);
  const [busy, setBusy] = useState<"" | "draft" | "suggest" | "many" | "adding">("");
  const [ideas, setIdeas] = useState<Idea[]>([]);
  const [picked, setPicked] = useState<string[]>([]);
  const [batch, setBatch] = useState<DesignerDraft[]>([]);
  const [keep, setKeep] = useState<string[]>([]);
  const edit = mode === "edit" && !!form;

  useEffect(() => {
    if (!mode) return;
    setBatch([]);
    setKeep([]);
    if (edit) setKind("one");
  }, [mode, edit]);

  const fail = (title: string) => (e: unknown) => notifications.show({ color: "proof", title, message: String(e) });

  async function draftOne(text: string) {
    setBusy("draft");
    try {
      const body: Record<string, unknown> = { request: text };
      if (edit) body.current = { slug: form!.original ?? form!.slug, meta: form!.meta, prompt: form!.prompt, options_yaml: yaml.dump(form!.options ?? {}) };
      onDraft(await api<DesignerDraft>("/designer/draft", { method: "POST", body }));
      setRequest("");
    } catch (e) {
      fail("The designer couldn't draft that")(e);
    } finally {
      setBusy("");
    }
  }
  async function draftMany(body: Record<string, unknown>) {
    setBusy("many");
    try {
      const r = await api<{ drafts: DesignerDraft[] }>("/designer/many", { method: "POST", body });
      setBatch(r.drafts);
      setKeep(r.drafts.map((d) => d.section.slug));
    } catch (e) {
      fail("The designer couldn't draft those")(e);
    } finally {
      setBusy("");
    }
  }
  async function suggest() {
    setBusy("suggest");
    try {
      const r = await api<{ ideas: Idea[] }>("/designer/suggest", { method: "POST" });
      setIdeas(r.ideas);
      setPicked([]);
    } catch (e) {
      fail("No suggestions this time")(e);
    } finally {
      setBusy("");
    }
  }
  async function addSelected() {
    setBusy("adding");
    try {
      await onAddMany(batch.filter((d) => keep.includes(d.section.slug)));
      setBatch([]);
    } finally {
      setBusy("");
    }
  }

  const examples = edit
    ? ["Shorter: only what needs action today", "Add a photo to the top story", "Weekdays only"]
    : kind === "many"
      ? ["A weekend page: things to do nearby, what's new to watch, one long read", "Everything about my Hack Club programs", "A Monday page that reviews last week"]
      : ["Eagles and Arsenal scores with Premier League headlines", "What's new on my media server this week", "A Monday traffic report for my websites"];

  return (
    <Modal opened={!!mode} onClose={onClose} size="xl" title={<Title order={3}>{edit ? `Change “${form?.meta.title}”` : "Design with AI"}</Title>}>
      <Stack>
        {!edit && (
          <SegmentedControl value={kind} onChange={(v) => setKind(v as "one" | "many" | "ideas")} w="fit-content"
            data={[{ value: "one", label: "One section" }, { value: "many", label: "Several at once" }, { value: "ideas", label: "Ideas for me" }]} />
        )}

        {batch.length > 0 ? (
          <Stack gap="sm">
            <Text size="sm" c="dimmed">Tick the sections to add. They're saved straight away and can be changed or undone like any other.</Text>
            {batch.map((d) => {
              const m = d.section.meta;
              const on = keep.includes(d.section.slug);
              return (
                <Sheet key={d.section.slug} withBorder p="sm" radius="sm" style={{ opacity: on ? 1 : 0.6 }}>
                  <Group align="flex-start" wrap="nowrap" gap="sm">
                    <Checkbox mt={3} checked={on} aria-label={`Add ${m.title}`}
                              onChange={(e) => setKeep((k) => (e.currentTarget.checked ? [...k, d.section.slug] : k.filter((x) => x !== d.section.slug)))} />
                    <Stack gap={4} style={{ flex: 1 }}>
                      <Group gap="xs"><Text fw={600}>{m.title}</Text>
                        <Badge size="xs" color="graphite" tt="none">{d.new_page?.title ?? m.page}</Badge>
                        <Badge size="xs" color={m.generator ? "teal" : "ink"} variant="light" tt="none">{m.generator ? `${m.generator} generator, no AI` : "AI agent"}</Badge>
                      </Group>
                      <Text size="sm">{d.explanation}</Text>
                      {!m.generator && m.tools?.length ? <Text size="xs" c="dimmed" ff="monospace">{m.tools.join(", ")}</Text> : null}
                      {d.warnings.map((w) => <Text key={w} size="xs" c="proof.7">{w}</Text>)}
                    </Stack>
                  </Group>
                </Sheet>
              );
            })}
            <Group>
              <Button loading={busy === "adding"} disabled={!keep.length} onClick={addSelected}>
                Add {keep.length} section{keep.length === 1 ? "" : "s"}
              </Button>
              <Button variant="default" onClick={() => setBatch([])}>Back</Button>
            </Group>
          </Stack>
        ) : kind === "ideas" && !edit ? (
          <Stack>
            <Text size="sm" c="dimmed">Suggestions based on your sources and what the paper doesn't cover yet. Pick any number and build them together.</Text>
            <Button w="fit-content" variant="default" loading={busy === "suggest"} disabled={!!busy} onClick={suggest}>
              {ideas.length ? "Suggest different ones" : "Suggest sections"}
            </Button>
            {ideas.length > 0 && (
              <>
                <SimpleGrid cols={{ base: 1, sm: 2 }}>
                  {ideas.map((i) => {
                    const on = picked.includes(i.request);
                    return (
                      <Sheet key={i.title} withBorder p="sm" radius="sm" style={{ cursor: "pointer", outline: on ? "2px solid var(--ink)" : undefined }}
                             onClick={() => setPicked((p) => (on ? p.filter((x) => x !== i.request) : [...p, i.request]))}>
                        <Group align="flex-start" wrap="nowrap" gap="sm">
                          <Checkbox mt={2} checked={on} readOnly aria-label={`Pick ${i.title}`} />
                          <Stack gap={4}>
                            <Group gap="xs"><Text fw={600}>{i.title}</Text><Badge size="xs" color="graphite" tt="none">{i.uses || "AI agent"}</Badge></Group>
                            <Text size="sm" c="dimmed">{i.why}</Text>
                          </Stack>
                        </Group>
                      </Sheet>
                    );
                  })}
                </SimpleGrid>
                <Button w="fit-content" loading={busy === "many"} disabled={!picked.length || !!busy} onClick={() => draftMany({ requests: picked })}>
                  Build {picked.length || ""} selected
                </Button>
              </>
            )}
          </Stack>
        ) : (
          <Stack>
            <Text size="sm" c="dimmed">
              {edit ? "Say what to change. You'll see the result before it's kept."
                : kind === "many" ? "Describe a page or a theme. The designer drafts a set of sections that work together, and you pick which to add."
                : "Say what you want in the paper. The designer uses a no-AI generator when one fits, otherwise picks the exact tools an AI section needs."}
            </Text>
            <Textarea autosize minRows={3} autoFocus value={request} placeholder={examples[0]} onChange={(e) => setRequest(e.currentTarget.value)}
                      onKeyDown={(e) => (e.metaKey || e.ctrlKey) && e.key === "Enter" && request.trim() && (kind === "many" ? draftMany({ request, count }) : draftOne(request))} />
            <Group gap={6}>{examples.map((x) => <Chip key={x} size="xs" checked={false} onChange={() => setRequest(x)}>{x}</Chip>)}</Group>
            <Group align="flex-end">
              {kind === "many" && !edit && (
                <NumberInput label="How many" min={2} max={8} w={110} value={count} onChange={setCount} />
              )}
              {kind === "many" && !edit ? (
                <Button loading={busy === "many"} disabled={!request.trim() || !!busy} onClick={() => draftMany({ request, count })}>Draft sections</Button>
              ) : (
                <Button loading={busy === "draft"} disabled={!request.trim() || !!busy} onClick={() => draftOne(request)}>{edit ? "Make the change" : "Draft section"}</Button>
              )}
            </Group>
          </Stack>
        )}
      </Stack>
    </Modal>
  );
}

function PageModal({ page, shared, onClose }: { page: PaperPage | "new" | null; shared: Shared; onClose: () => void }) {
  const [p, setP] = useState<PaperPage>({ id: "", title: "" });
  useEffect(() => {
    if (page) setP(page === "new" ? { id: "", title: "" } : page);
  }, [page]);
  const isNew = page === "new";
  async function submit() {
    const title = p.title.trim();
    if (!title) return;
    if (isNew) {
      let id = slugify(title) || "page";
      for (let i = 2; shared.pages.some((x) => x.id === id); i++) id = `${slugify(title)}-${i}`;
      await shared.savePages([...shared.pages, { ...p, id, title }]);
    } else await shared.savePages(shared.pages.map((x) => (x.id === p.id ? { ...p, title } : x)));
    onClose();
  }
  return (
    <Modal opened={!!page} onClose={onClose} title={<Title order={3}>{isNew ? "Add a page" : "Page settings"}</Title>}>
      <Stack>
        <TextInput label="Title" placeholder="Sports, The News, Weekend" value={p.title} autoFocus onChange={(e) => setP({ ...p, title: e.currentTarget.value })} />
        <ModelSelect label="Model for this page's AI sections" description="A section can still pick its own."
                     value={p.model ?? ""} onChange={(id) => setP({ ...p, model: id || undefined })}
                     models={shared.models} tests={shared.tests} testing={shared.testing} onTest={shared.testModel}
                     defaultLabel={`Same as reporters (${shared.roleModel("reporter") || "not set"})`} />
        <Group justify="flex-end"><Button variant="default" onClick={onClose}>Cancel</Button><Button disabled={!p.title.trim()} onClick={submit}>{isNew ? "Add page" : "Save"}</Button></Group>
      </Stack>
    </Modal>
  );
}

function RenameModal({ section, onClose, onRename }: { section: Section | null; onClose: () => void; onRename: (s: Section, t: string) => void }) {
  const [t, setT] = useState("");
  useEffect(() => setT(section?.meta.title ?? ""), [section]);
  return (
    <Modal opened={!!section} onClose={onClose} title={<Title order={3}>Rename section</Title>}>
      <form onSubmit={(e) => (e.preventDefault(), section && t.trim() && onRename(section, t.trim()))}>
        <Stack>
          <TextInput label="Title" value={t} autoFocus onChange={(e) => setT(e.currentTarget.value)} />
          <Group justify="flex-end"><Button variant="default" onClick={onClose}>Cancel</Button><Button type="submit" disabled={!t.trim()}>Rename</Button></Group>
        </Stack>
      </form>
    </Modal>
  );
}
