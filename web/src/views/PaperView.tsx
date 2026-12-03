import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import yaml from "js-yaml";
import {
  Accordion, ActionIcon, AppShell, Badge, Box, Button, Checkbox, Drawer, Group, Input, Loader, Menu, Modal,
  NavLink, NumberInput, ScrollArea, SegmentedControl, Select, SimpleGrid, Stack, Switch, TagsInput, Text, Textarea, TextInput,
  Title, Tooltip,
} from "@mantine/core";
import { useMediaQuery } from "@mantine/hooks";
import { notifications } from "@mantine/notifications";
import {
  IconCopy, IconDots, IconFileText, IconHistory, IconPencil, IconPlayerPlay, IconPlus, IconSettings, IconTrash,
  IconArrowsMove, IconEye, IconEyeOff, IconWand, IconArrowUp, IconArrowDown, IconDeviceTablet, IconX, IconChevronDown,
} from "@tabler/icons-react";
import { api, slugify, type HealthReport, type DesignerDraft, type EditionInfo, type Idea, type PaperPage, type Section, type SectionMeta } from "../api";
import type { BuildApi, ProofApi, Shared } from "../App";
import { ModelSelect } from "../ui/ModelSelect";
import { ToolsBySource } from "../ui/ToolsBySource";
import { OptionsForm } from "../ui/OptionsForm";
import { DaysPicker, describeDays, readDays } from "../ui/DaysPicker";
import { WhenEditor, describeWhen } from "../ui/WhenEditor";
import { SECTION_STATUS } from "../ui/ops";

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

export default function PaperView({ build, shared, previewKey, editions, proof, navTop, closeNav, openHistory, selected, onSelect }: {
  build: BuildApi;
  proof: ProofApi;
  navTop: ReactNode;
  closeNav: () => void;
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
  // Drag to reorder in the folio: the section being dragged, and where it would land (page + index in that page).
  const [drag, setDrag] = useState<string | null>(null);
  const [drop, setDrop] = useState<{ page: string; index: number } | null>(null);
  const [renaming, setRenaming] = useState<Section | null>(null);
  const [health, setHealth] = useState<Record<string, HealthReport["sections"][number]>>({});
  useEffect(() => {
    api<HealthReport>("/health/sections?days=7")
      .then((r) => setHealth(Object.fromEntries(r.sections.map((x) => [x.slug, x]))))
      .catch(() => {});
  }, [previewKey]);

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
  const slugsOn = (pageId: string) => sections.filter((s) => pageOf(s) === pageId).map((s) => s.slug);
  /** Put a section on `page` at `index` (counted before it is taken out), saved as one change. */
  async function arrange(slug: string, page: string, index: number) {
    const s = sections.find((x) => x.slug === slug);
    const from = s && pageOf(s);
    if (!s || !from) return;
    const target = slugsOn(page);
    const old = target.indexOf(slug);
    if (old !== -1) {
      target.splice(old, 1);
      if (old < index) index--;
      if (old === index) return; // dropped where it already is
    }
    target.splice(Math.max(0, Math.min(index, target.length)), 0, slug);
    const pages: Record<string, string[]> = { [page]: target };
    if (from !== page) pages[from] = slugsOn(from).filter((x) => x !== slug);
    try {
      const r = await api<{ sections: Section[] }>("/sections/arrange", { method: "POST", body: { pages } });
      setSections(r.sections);
      // Keep the open section's edits, but take its new place so autosave doesn't move it back.
      setForm((f) => {
        const n = f?.original ? r.sections.find((x) => x.slug === f.original) : undefined;
        return f && n ? { ...f, meta: { ...f.meta, page: n.meta.page, order: n.meta.order } } : f;
      });
    } catch (e) {
      notifications.show({ color: "proof", title: "Not moved", message: String(e) });
    }
  }
  function endDrag() {
    setDrag(null);
    setDrop(null);
  }
  function dropHere(e: React.DragEvent) {
    e.preventDefault();
    e.stopPropagation(); // a row's drop must not bubble to its page group and save twice
    if (drag && drop) void arrange(drag, drop.page, drop.index);
    endDrag();
  }
  function overRow(e: React.DragEvent, page: string, i: number) {
    if (!drag) return;
    e.preventDefault();
    e.stopPropagation();
    e.dataTransfer.dropEffect = "move";
    const r = e.currentTarget.getBoundingClientRect();
    const index = e.clientY < r.top + r.height / 2 ? i : i + 1;
    if (drop?.page !== page || drop.index !== index) setDrop({ page, index });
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

  const latest = editions[0]?.id;
  const anchor = slugify(form?.meta.title || "");
  const gen = shared.generators.find((g) => g.name === form?.meta.generator);
  const running = !!build.state?.running;
  const runningThis = running && !!form && !!build.state?.only?.includes(form.slug);
  const pagesForSelect = form?.newPage && !shared.pages.some((p) => p.id === form.newPage!.id) ? [...shared.pages, form.newPage] : shared.pages;
  const defaults = useMemo(() => (gen ? parseYaml(gen.default_options_yaml) : {}), [gen]);
  const pageModel = shared.pages.find((x) => x.id === (form?.meta.page || firstPage))?.model;

  const wide = useMediaQuery("(min-width: 75em)", true);
  const [proofDrawer, setProofDrawer] = useState(false);
  const pick = (s: Section) => {
    if (form?.original !== s.slug && okToLeave()) setForm({ ...s, original: s.slug });
    closeNav();
  };
  const daysOf = (m: SectionMeta) => m.days ?? m.weekdays;
  const kindOf = (s: Section) => {
    const kind = s.meta.generator ? "No AI" : "AI";
    return readDays(daysOf(s.meta)).mode === "all" ? kind : `${kind}, ${describeDays(daysOf(s.meta))}`;
  };
  /** A dot only when the last build had trouble with this section (failed, or nothing to print). */
  const healthDot = (slug: string) => {
    const h = health[slug];
    if (!h || (h.last.status !== "failed" && h.last.status !== "empty")) return null;
    const [words, tone] = SECTION_STATUS[h.last.status];
    return (
      <Tooltip label={`${words} in the last build${h.last.reason ? `: ${h.last.reason.slice(0, 120)}` : ""}`} multiline maw={300}>
        <span className="dot" data-tone={tone || undefined} aria-label={words} style={{ marginLeft: 8, verticalAlign: "1px" }} />
      </Tooltip>
    );
  };
  const proofShown = wide ? proof.shown : proofDrawer;
  async function runThis(fresh: boolean) {
    if (!form) return;
    if (dirty && !(await save(form))) return;
    build.start([form.slug], false, fresh).catch((e) => notifications.show({ color: "proof", message: String(e) }));
  }
  const toggleProof = () => (wide ? proof.toggle() : setProofDrawer((o) => !o));

  return (
    <>
      {/* ---------------- folio: the paper's pages and sections, in reading order ---------------- */}
      <AppShell.Navbar className="shell-side">
        <AppShell.Section className="narrow-only" style={{ borderBottom: "1px solid var(--line)" }}>
          {navTop}
        </AppShell.Section>
        <AppShell.Section className="folio-tools">
          <Button fullWidth variant="default" justify="flex-start" leftSection={<IconWand size={16} />}
                  onClick={() => okToLeave() && (setDesigner("new"), closeNav())}>Design a section with AI</Button>
          <Button fullWidth variant="subtle" color="pencil" justify="flex-start" leftSection={<IconPlus size={16} />}
                  onClick={() => (newBlank(), closeNav())}>Start from a blank section</Button>
        </AppShell.Section>
        <AppShell.Section grow component={ScrollArea}>
          {shared.pages.map((p, pi) => {
            const inPage = sections.filter((s) => pageOf(s) === p.id);
            return (
            <section key={p.id} className="folio-group" aria-label={p.title}
                     data-drop={drag && drop?.page === p.id && drop.index >= inPage.length ? "end" : undefined}
                     onDragOver={(e) => {
                       if (!drag) return;
                       e.preventDefault();
                       if (drop?.page !== p.id || drop.index !== inPage.length) setDrop({ page: p.id, index: inPage.length });
                     }}
                     onDrop={dropHere}>
              <div className="folio-head">
                <Text className="folio-page" truncate>{p.title}</Text>
                {p.model && <Tooltip label={`AI sections here use ${p.model}`}><span className="folio-kind">Own model</span></Tooltip>}
                <span className="folio-count tnum" aria-label={`${inPage.length} sections`}>{inPage.length}</span>
                <Menu position="bottom-end" withinPortal>
                  <Menu.Target>
                    <ActionIcon className="folio-menu" variant="subtle" color="pencil" size="md" aria-label={`${p.title} page actions`}><IconDots size={16} /></ActionIcon>
                  </Menu.Target>
                  <Menu.Dropdown>
                    <Menu.Item leftSection={<IconSettings size={14} />} onClick={() => setPageDialog(p)}>Page settings</Menu.Item>
                    <Menu.Item leftSection={<IconPlus size={14} />} onClick={() => (newBlank(p.id), closeNav())}>Add a section here</Menu.Item>
                    <Menu.Item leftSection={<IconArrowUp size={14} />} disabled={pi === 0} onClick={() => movePage(p, -1)}>Move page up</Menu.Item>
                    <Menu.Item leftSection={<IconArrowDown size={14} />} disabled={pi === shared.pages.length - 1} onClick={() => movePage(p, 1)}>Move page down</Menu.Item>
                    <Menu.Divider />
                    <Menu.Item color="proof" leftSection={<IconTrash size={14} />} disabled={shared.pages.length <= 1} onClick={() => deletePage(p)}>Delete page</Menu.Item>
                  </Menu.Dropdown>
                </Menu>
              </div>
              <div>
                {inPage.map((s, i) => (
                  <div key={s.slug} className="folio-row" draggable
                       data-dragging={drag === s.slug || undefined}
                       data-drop={drag && drop?.page === p.id && drop.index === i && drag !== s.slug ? "before" : undefined}
                       onDragStart={(e) => {
                         e.dataTransfer.setData("text/plain", s.slug);
                         e.dataTransfer.effectAllowed = "move";
                         setDrag(s.slug);
                       }}
                       onDragOver={(e) => overRow(e, p.id, i)}
                       onDrop={dropHere}
                       onDragEnd={endDrag}>
                    <NavLink
                      className="folio-item"
                      active={form?.original === s.slug}
                      variant="subtle"
                      data-off={s.meta.enabled === false || undefined}
                      label={<>{s.meta.title || s.slug}{healthDot(s.slug)}</>}
                      rightSection={<span className="folio-kind">{kindOf(s)}</span>}
                      onClick={() => pick(s)}
                    />
                    <Menu position="bottom-end" withinPortal>
                      <Menu.Target>
                        <ActionIcon className="folio-menu" variant="subtle" color="pencil" size="md" aria-label={`${s.meta.title || s.slug} actions`}><IconDots size={16} /></ActionIcon>
                      </Menu.Target>
                      <Menu.Dropdown>
                        <Menu.Item leftSection={<IconPencil size={14} />} onClick={() => setRenaming(s)}>Rename</Menu.Item>
                        <Menu.Item leftSection={<IconCopy size={14} />} onClick={() => duplicate(s)}>Duplicate</Menu.Item>
                        <Menu.Item leftSection={<IconHistory size={14} />} onClick={() => openHistory(`sections/${s.slug}.md`)}>History</Menu.Item>
                        <Menu.Item leftSection={<IconArrowUp size={14} />} disabled={i === 0} onClick={() => arrange(s.slug, p.id, i - 1)}>Move up</Menu.Item>
                        <Menu.Item leftSection={<IconArrowDown size={14} />} disabled={i === inPage.length - 1} onClick={() => arrange(s.slug, p.id, i + 2)}>Move down</Menu.Item>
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
                  </div>
                ))}
                {form && !form.original && (form.meta.page || firstPage) === p.id && (
                  <NavLink className="folio-item needs-review" active variant="subtle" label={form.meta.title || "New section"}
                           rightSection={<span className="folio-kind">Not saved yet</span>} />
                )}
                <div className="folio-drop-end" aria-hidden />
              </div>
            </section>
            );
          })}
        </AppShell.Section>
        <AppShell.Section className="folio-foot">
          <Button variant="subtle" color="pencil" size="sm" justify="flex-start" fullWidth leftSection={<IconPlus size={15} />} onClick={() => setPageDialog("new")}>
            Add a page
          </Button>
        </AppShell.Section>
      </AppShell.Navbar>

      {/* ---------------- the section ---------------- */}
      <AppShell.Main className="editor-pane">
        {!form ? (
          <div className="doc">
            <Stack align="flex-start">
              <Title order={2}>Your paper has no sections yet</Title>
              <Text c="dimmed">Describe one and let the designer build it, or start from a blank section.</Text>
              <Group><Button leftSection={<IconWand size={16} />} onClick={() => setDesigner("new")}>Design with AI</Button>
                <Button variant="default" onClick={() => newBlank()}>Blank section</Button></Group>
            </Stack>
          </div>
        ) : (
          <>
          <div className="pane-bar">
            <div className="pane-where">
              <b>{pagesForSelect.find((p) => p.id === (form.meta.page || firstPage))?.title ?? ""}</b>
              <Text span size="sm" c={saveState === "error" ? "proof" : "dimmed"} aria-live="polite">
                {form.draftNote ? "Draft" : saveState === "saving" || dirty ? "Saving" : saveState === "error" ? "Not saved" : form.original ? "Saved" : ""}
              </Text>
            </div>
            <Group gap={4} wrap="nowrap">
              <Tooltip label="Describe a change and let AI make it"><ActionIcon variant="subtle" color="pencil" size="lg" aria-label="Edit with AI" onClick={() => setDesigner("edit")}><IconWand size={18} /></ActionIcon></Tooltip>
              {form.original && <Tooltip label="Earlier versions"><ActionIcon variant="subtle" color="pencil" size="lg" aria-label="History" onClick={() => openHistory(`sections/${form.original}.md`)}><IconHistory size={18} /></ActionIcon></Tooltip>}
              <Tooltip label={proofShown ? "Hide the proof" : "Show the proof"}>
                <ActionIcon variant={proofShown ? "light" : "subtle"} color={proofShown ? undefined : "pencil"} size="lg" aria-pressed={proofShown}
                            aria-label={proofShown ? "Hide the proof" : "Show the proof"} onClick={toggleProof}>
                  <IconDeviceTablet size={18} />
                </ActionIcon>
              </Tooltip>
              <div className="split" style={{ marginLeft: 6 }}>
                <Button variant="default" leftSection={runningThis ? <Loader size={14} /> : <IconPlayerPlay size={15} />} disabled={running || !!form.draftNote}
                        onClick={() => runThis(false)}>
                  {runningThis ? "Running" : "Run section"}
                </Button>
                <Menu position="bottom-end">
                  <Menu.Target>
                    <ActionIcon variant="default" size={36} disabled={running || !!form.draftNote} aria-label="More ways to run">
                      <IconChevronDown size={15} />
                    </ActionIcon>
                  </Menu.Target>
                  <Menu.Dropdown>
                    <Menu.Item onClick={() => runThis(true)}>Run fresh</Menu.Item>
                    <Menu.Label>Rewrites it even if nothing it reads has changed.</Menu.Label>
                  </Menu.Dropdown>
                </Menu>
              </div>
            </Group>
          </div>
          <div className="doc">
          <Stack gap="xl">
            <TextInput
              className="title-input" variant="unstyled" aria-label="Section title" value={form.meta.title ?? ""} placeholder="Section title"
              onChange={(e) => setMeta({ title: e.currentTarget.value })}
            />

            {form.draftNote && (
              <div className="draft-note" role="status">
                <Stack gap="xs">
                  <Text fw={600}>{form.original ? "AI's proposed change" : "AI's draft"}</Text>
                  <Text size="sm">{form.draftNote.explanation}</Text>
                  {form.draftNote.warnings.map((w) => <Text key={w} size="sm" c="proof">{w}</Text>)}
                  {form.newPage && <Text size="sm">Keeping it also adds the page “{form.newPage.title}”.</Text>}
                  <Group gap="xs" mt={4}>
                    <Button size="sm" onClick={() => save({ ...form, draftNote: undefined })}>Keep</Button>
                    <Button size="sm" variant="subtle" color="pencil" onClick={() => load(form.original)}>Discard</Button>
                  </Group>
                </Stack>
              </div>
            )}

            <SimpleGrid className="doc-block" cols={{ base: 1, sm: 2 }} spacing="lg">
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
              <Stack gap="lg" className="doc-block">
                <Text size="sm" c="dimmed" className="measure">{gen.description}</Text>
                <OptionsForm schema={gen.schema} value={form.options ?? {}} defaults={defaults}
                             onChange={(options) => setForm({ ...form, options })}
                             servers={Object.keys(shared.catalog).filter((x) => x !== "builtin")} />
              </Stack>
            ) : (
              <>
                <Stack gap="xl" className="doc-block">
                <Textarea className="brief" label="What to cover" description="The reporter's brief: what to look up, what matters, what to skip."
                          autosize minRows={5} maxRows={20} value={form.prompt}
                          onChange={(e) => setForm({ ...form, prompt: e.currentTarget.value })} />
                <Textarea label="Instructions for this section" description="Tone, length and priorities for this section only. They win over the paper-wide instructions."
                          autosize minRows={2} maxRows={8} placeholder="Only the three things I must act on. Skip anything automated."
                          value={form.meta.instructions ?? ""} onChange={(e) => setMeta({ instructions: e.currentTarget.value || undefined })} />
                </Stack>
                <Input.Wrapper className="doc-block" label="Sources and tools" description="Tick a source to use it. Pick tools from its list to limit the section to those; leave it empty for all.">
                  <Box mt={6}>
                    <ToolsBySource catalog={shared.catalog} loading={shared.catalogLoading} servers={form.meta.servers}
                                   tools={form.meta.tools} onChange={({ servers, tools }) => setMeta({ servers, tools })} />
                  </Box>
                </Input.Wrapper>
                <Stack gap="xl" className="doc-block">
                <ModelSelect
                  label="Model" description="Which model writes this section."
                  value={form.meta.model ?? ""} onChange={(id) => setMeta({ model: id || undefined })}
                  models={shared.models} tests={shared.tests} testing={shared.testing} onTest={shared.testModel}
                  defaultLabel={`${pageModel ? "Same as its page" : "Same as reporters"} (${pageModel || shared.roleModel("reporter") || "not set"})`}
                />
                <SimpleGrid cols={{ base: 1, xs: 3 }} spacing="lg">
                  <NumberInput label="Cards at most" min={1} max={12} placeholder="4" value={form.meta.max_cards ?? ""} onChange={(v) => setMeta({ max_cards: v === "" ? undefined : Number(v) })} />
                  <NumberInput label="Photos at most" min={0} max={6} placeholder="2" value={form.meta.max_images ?? ""} onChange={(v) => setMeta({ max_images: v === "" ? undefined : Number(v) })} />
                  <NumberInput label="Research steps at most" min={1} max={40} placeholder="12" value={form.meta.max_steps ?? ""} onChange={(v) => setMeta({ max_steps: v === "" ? undefined : Number(v) })} />
                </SimpleGrid>
                </Stack>
              </>
            )}

            <div className="doc-block">
            <Group justify="space-between" align="flex-end" gap="lg">
              <DaysPicker label="Runs on" value={daysOf(form.meta)}
                          onChange={(days) => setMeta({ days, weekdays: undefined })} />
              <Switch label={form.meta.enabled === false ? "Off" : "In the paper"} checked={form.meta.enabled !== false}
                      onChange={(e) => setMeta({ enabled: e.currentTarget.checked ? undefined : false })} />
            </Group>
            <Accordion variant="default" chevronPosition="left" multiple mt="lg" style={{ borderTop: "1px solid var(--rule)" }}>
              <Accordion.Item value="when">
                <Accordion.Control>
                  <Text size="sm" c="dimmed">{form.meta.when && Object.keys(form.meta.when).length ? `Only when there's ${describeWhen(form.meta.when)}` : "Only when (conditions)"}</Text>
                </Accordion.Control>
                <Accordion.Panel>
                  <WhenEditor value={form.meta.when} onChange={(when) => setMeta({ when })} />
                </Accordion.Panel>
              </Accordion.Item>
              {!gen && (
                <Accordion.Item value="reuse">
                  <Accordion.Control>
                    <Text size="sm" c="dimmed">{form.meta.reuse_if_unchanged === false ? "Rewritten every build" : "Reused when nothing changed"}</Text>
                  </Accordion.Control>
                  <Accordion.Panel>
                    <Stack gap="md">
                      <Switch label="Reprint the last cards when nothing it reads has changed"
                              description="Each build first repeats the section's tool calls without the model. If every result is the same, the cards are reprinted and no tokens are spent."
                              checked={form.meta.reuse_if_unchanged !== false}
                              onChange={(e) => setMeta({ reuse_if_unchanged: e.currentTarget.checked ? undefined : false })} />
                      {form.meta.reuse_if_unchanged !== false && (
                        <TagsInput label="Fields to ignore when comparing" placeholder={form.meta.reuse_ignore?.length ? "" : "updated_at, fetched_at"}
                                   description="Keys in the tool results that change on every call without meaning anything new."
                                   value={form.meta.reuse_ignore ?? []} onChange={(v) => setMeta({ reuse_ignore: v.length ? v : undefined })} />
                      )}
                    </Stack>
                  </Accordion.Panel>
                </Accordion.Item>
              )}
              <Accordion.Item value="adv">
                <Accordion.Control><Text size="sm" c="dimmed">Position and file</Text></Accordion.Control>
                <Accordion.Panel>
                  <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="lg">
                    <NumberInput label="Position on its page" description="Lower comes first." value={form.meta.order ?? ""} onChange={(v) => setMeta({ order: v === "" ? undefined : Number(v) })} />
                    <TextInput label="File" leftSection={<IconFileText size={14} />} description={`sections/${form.slug}.md`} value={form.slug}
                               onChange={(e) => setForm({ ...form, slug: e.currentTarget.value.toLowerCase().replace(/[^a-z0-9_-]/g, "-") })} />
                  </SimpleGrid>
                </Accordion.Panel>
              </Accordion.Item>
            </Accordion>
            </div>
          </Stack>
          </div>
          </>
        )}
      </AppShell.Main>

      {/* ---------------- the proof ---------------- */}
      <AppShell.Aside className="shell-side">
        <Proof latest={latest} previewKey={previewKey} anchor={anchor} build={build} onHide={proof.toggle} />
      </AppShell.Aside>
      <Drawer opened={!wide && proofDrawer} onClose={() => setProofDrawer(false)} position="right" size={460} styles={{ body: { padding: 0 } }} title={<Text className="pane-title">Proof</Text>}>
        <Proof latest={latest} previewKey={previewKey} anchor={anchor} build={build} />
      </Drawer>

      <DesignerModal mode={designer} form={form} onClose={() => setDesigner(null)} onDraft={applyDraft} onAddMany={addMany} />
      <PageModal page={pageDialog} shared={shared} onClose={() => setPageDialog(null)} />
      <RenameModal section={renaming} onClose={() => setRenaming(null)} onRename={(s, t) => rename(s, t).then(() => setRenaming(null))} />
    </>
  );
}

function Proof({ latest, previewKey, anchor, build, onHide }: { latest?: string; previewKey: number; anchor: string; build: BuildApi; onHide?: () => void }) {
  const [mode, setMode] = useState<"kindle" | "web">("kindle");
  const st = build.state;
  return (
    <div>
      <div className="pane-head">
        <Box style={{ minWidth: 0 }}>
          {onHide && <div className="pane-title">Proof</div>}
          {latest && <Text size="xs" c="dimmed" truncate>{new Date(latest + "T12:00").toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}</Text>}
        </Box>
        <Group gap={4} wrap="nowrap">
          <SegmentedControl size="xs" value={mode} onChange={(v) => setMode(v as "kindle" | "web")}
                            data={[{ value: "kindle", label: "E-reader" }, { value: "web", label: "Web" }]} />
          {onHide && (
            <Tooltip label="Hide the proof">
              <ActionIcon variant="subtle" color="pencil" aria-label="Hide the proof" onClick={onHide}><IconX size={16} /></ActionIcon>
            </Tooltip>
          )}
        </Group>
      </div>
      {st?.only && (st.running || st.log.length > 0) && (
        <Box className="well build-log">
          <Text size="xs" ff="monospace" style={{ whiteSpace: "pre-wrap" }}>{st.log.slice(-8).join("\n") || "Starting"}</Text>
        </Box>
      )}
      {st?.error && !st.running && <Text size="xs" c="proof" px="md" pt="sm">{st.error}</Text>}
      {latest ? (
        <div className="proof-wrap">
          <div className={`proof ${mode === "web" ? "web" : ""}`}>
            <iframe key={`${latest}-${previewKey}-${anchor}-${mode}`} width={360} height={540} title="Proof of the paper"
                    src={`/editions/${latest}${mode === "kindle" ? ".kindle" : ""}.html?v=${previewKey}#${anchor}`} />
          </div>
        </div>
      ) : <Text size="sm" c="dimmed" p="md">Build the paper to see a proof here.</Text>}
    </div>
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
                <div key={d.section.slug} className="choice" data-on={on || undefined}>
                  <Group align="flex-start" wrap="nowrap" gap="sm">
                    <Checkbox mt={3} checked={on} aria-label={`Add ${m.title}`}
                              onChange={(e) => setKeep((k) => (e.currentTarget.checked ? [...k, d.section.slug] : k.filter((x) => x !== d.section.slug)))} />
                    <Stack gap={4} style={{ flex: 1 }}>
                      <Group gap="xs"><Text fw={600}>{m.title}</Text>
                        <Badge size="sm" color="pencil">{d.new_page?.title ?? m.page}</Badge>
                        <Badge size="sm" color={m.generator ? "slate" : "pencil"}>{m.generator ? `${m.generator} generator, no AI` : "AI agent"}</Badge>
                      </Group>
                      <Text size="sm">{d.explanation}</Text>
                      {!m.generator && m.tools?.length ? <Text size="xs" c="dimmed" ff="monospace">{m.tools.join(", ")}</Text> : null}
                      {d.warnings.map((w) => <Text key={w} size="xs" c="proof">{w}</Text>)}
                    </Stack>
                  </Group>
                </div>
              );
            })}
            <Group>
              <Button loading={busy === "adding"} disabled={!keep.length} onClick={addSelected}>
                Add {keep.length} section{keep.length === 1 ? "" : "s"}
              </Button>
              <Button variant="subtle" color="pencil" onClick={() => setBatch([])}>Back</Button>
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
                      <div key={i.title} className="choice" data-clickable data-on={on || undefined}
                           onClick={() => setPicked((p) => (on ? p.filter((x) => x !== i.request) : [...p, i.request]))}>
                        <Group align="flex-start" wrap="nowrap" gap="sm">
                          <Checkbox mt={2} checked={on} aria-label={`Pick ${i.title}`} onClick={(e) => e.stopPropagation()}
                                    onChange={() => setPicked((p) => (on ? p.filter((x) => x !== i.request) : [...p, i.request]))} />
                          <Stack gap={4}>
                            <Group gap="xs"><Text fw={600}>{i.title}</Text><Badge size="sm" color="pencil">{i.uses || "AI agent"}</Badge></Group>
                            <Text size="sm" c="dimmed">{i.why}</Text>
                          </Stack>
                        </Group>
                      </div>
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
            <Group gap={6}>{examples.map((x) => <Button key={x} size="compact-sm" variant="default" fw={400} h="auto" py={4} maw="100%" styles={{ label: { whiteSpace: "normal", textAlign: "left" } }} onClick={() => setRequest(x)}>{x}</Button>)}</Group>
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
        <DaysPicker label="In the paper on" description="On other days the whole page and its sections are left out."
                    value={p.days} onChange={(days) => setP({ ...p, days })} />
        <DaysPicker label="Leads the paper on" description="On these days the page moves to the front." allLabel="Never"
                    value={p.lead_on} onChange={(lead_on) => setP({ ...p, lead_on })} />
        <Group justify="flex-end"><Button variant="subtle" color="pencil" onClick={onClose}>Cancel</Button><Button disabled={!p.title.trim()} onClick={submit}>{isNew ? "Add page" : "Save"}</Button></Group>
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
          <Group justify="flex-end"><Button variant="subtle" color="pencil" onClick={onClose}>Cancel</Button><Button type="submit" disabled={!t.trim()}>Rename</Button></Group>
        </Stack>
      </form>
    </Modal>
  );
}
