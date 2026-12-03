import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  ActionIcon, Anchor, AppShell, Burger, Button, Center, Group, Loader, PasswordInput, Stack, Text, Title, Tooltip,
  useComputedColorScheme, useMantineColorScheme,
} from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import { notifications } from "@mantine/notifications";
import { IconExternalLink, IconMoon, IconPlayerPlay, IconSun } from "@tabler/icons-react";
import {
  api, AUTH_EVENT, AuthError, setToken, type BuildState, type Catalog, type Config, type EditionInfo, type GeneratorInfo,
  type ModelTest, type PaperPage, type Settings,
} from "./api";
import { EnvContext } from "./ui/EnvField";
import PaperView from "./views/PaperView";
import PreviewView from "./views/PreviewView";
import AskView from "./views/AskView";
import TravelView from "./views/TravelView";
import SourcesView from "./views/SourcesView";
import ModelsView from "./views/ModelsView";
import HistoryView from "./views/HistoryView";
import SettingsView from "./views/SettingsView";
import JobsView from "./views/JobsView";
import HealthView from "./views/HealthView";
import BackupsView from "./views/BackupsView";
import AlertsView from "./views/AlertsView";
import RemoteView from "./views/RemoteView";
import InboxView from "./views/InboxView";
import ControlView from "./views/ControlView";
import ResearchView from "./views/ResearchView";

const VIEWS = [
  { id: "paper", label: "Paper" },
  { id: "preview", label: "Preview" },
  { id: "ask", label: "Ask" },
  { id: "inbox", label: "Inbox" },
  { id: "research", label: "Research" },
  { id: "travel", label: "Travel" },
  { id: "sources", label: "Sources" },
  { id: "models", label: "Models" },
  { id: "jobs", label: "Operations" },
  { id: "history", label: "History" },
  { id: "settings", label: "Settings" },
] as const;
/** Places reached from inside a view (Operations' tabs) and the standalone phone page. */
const OTHER_VIEWS = ["health", "backups", "alerts", "remote", "control"] as const;
const OPS_VIEWS = ["jobs", "health", "backups", "alerts", "remote"];
export type ViewId = (typeof VIEWS)[number]["id"] | (typeof OTHER_VIEWS)[number];

/** Whether the proof column is showing on a wide screen. Remembered per browser. */
export type ProofApi = { shown: boolean; toggle: () => void };
const PROOF_KEY = "kindle-update.proof";
function useProofToggle(): ProofApi {
  const [shown, setShown] = useState(() => {
    try {
      return localStorage.getItem(PROOF_KEY) !== "hidden";
    } catch {
      return true;
    }
  });
  const toggle = useCallback(() => setShown((v) => {
    try {
      localStorage.setItem(PROOF_KEY, v ? "hidden" : "shown");
    } catch {
      /* storage unavailable: the choice lasts for this page */
    }
    return !v;
  }), []);
  return { shown, toggle };
}

export type BuildApi = { state: BuildState | null; start: (only?: string[], send?: boolean, fresh?: boolean) => Promise<void> };

export type SettingsApi = {
  draft: Config;
  update: (fn: (c: Config) => Config) => void;
  saveIfDirty: () => Promise<void>;
  saveState: "" | "saving" | "saved" | "error";
};

/** Data several views share: tool catalog, models + checks, generators, the paper's pages. */
export type Shared = {
  catalog: Catalog;
  catalogLoading: boolean;
  refreshCatalog: (server?: string) => Promise<void>;
  models: string[];
  modelsError: string;
  tests: Record<string, ModelTest>;
  testing: Set<string>;
  testModel: (id: string) => Promise<void>;
  reloadModels: () => Promise<void>;
  generators: GeneratorInfo[];
  pages: PaperPage[];
  savePages: (pages: PaperPage[]) => Promise<void>;
  defaultModel: string;
  roleModel: (role: string) => string;
  sectionsVersion: number;
  bumpSections: () => void;
};

function useBuild(onAuth: () => void, onFinished: () => void, epoch = 0): BuildApi {
  const [state, setState] = useState<BuildState | null>(null);
  const timer = useRef<number>();
  const wasRunning = useRef(false);
  const poll = useCallback(async () => {
    try {
      const s = await api<BuildState>("/build");
      setState(s);
      if (wasRunning.current && !s.running) onFinished();
      wasRunning.current = s.running;
      if (s.running) timer.current = window.setTimeout(poll, 1000);
    } catch (e) {
      if (e instanceof AuthError) onAuth();
    }
  }, [onAuth, onFinished]);
  useEffect(() => {
    poll();
    return () => window.clearTimeout(timer.current);
  }, [poll, epoch]);
  const start = useCallback(async (only?: string[], send = false, fresh = false) => {
    const s = await api<BuildState>("/build", { method: "POST", body: { only, send, fresh } });
    setState(s);
    wasRunning.current = true;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(poll, 700);
  }, [poll]);
  return { state, start };
}

function useSharedData(onAuth: () => void, epoch = 0) {
  const [catalog, setCatalog] = useState<Catalog>({});
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [models, setModels] = useState<string[]>([]);
  const [modelsError, setModelsError] = useState("");
  const [tests, setTests] = useState<Record<string, ModelTest>>({});
  const [testing, setTesting] = useState<Set<string>>(new Set());
  const [generators, setGenerators] = useState<GeneratorInfo[]>([]);
  const [pages, setPages] = useState<PaperPage[]>([]);
  const [sectionsVersion, setSectionsVersion] = useState(0);

  const guard = useCallback(async <T,>(fn: () => Promise<T>): Promise<T | undefined> => {
    try {
      return await fn();
    } catch (e) {
      if (e instanceof AuthError) onAuth();
      return undefined;
    }
  }, [onAuth]);

  const refreshCatalog = useCallback(async (server?: string) => {
    setCatalogLoading(true);
    const q = server ? `?refresh=1&server=${encodeURIComponent(server)}` : "";
    const r = await guard(() => api<{ servers: Catalog }>(`/tools${q}`));
    if (r) setCatalog(r.servers);
    setCatalogLoading(false);
  }, [guard]);

  const reloadModels = useCallback(async () => {
    const r = await guard(() => api<{ ok: boolean; models: string[]; tests: Record<string, ModelTest>; error?: string }>("/llm/models"));
    if (r) {
      setModels(r.models);
      setTests(r.tests || {});
      setModelsError(r.ok ? "" : r.error || "Couldn't list models");
    }
  }, [guard]);

  const testModel = useCallback(async (id: string) => {
    setTesting((t) => new Set(t).add(id));
    const r = await guard(() => api<ModelTest>("/llm/test", { method: "POST", body: { model: id } }));
    if (r) setTests((t) => ({ ...t, [id]: r }));
    setTesting((t) => {
      const n = new Set(t);
      n.delete(id);
      return n;
    });
  }, [guard]);

  const reloadPages = useCallback(async () => {
    const r = await guard(() => api<{ pages: PaperPage[] }>("/paper-pages"));
    if (r) setPages(r.pages);
  }, [guard]);

  const savePages = useCallback(async (next: PaperPage[]) => {
    const r = await api<{ pages: PaperPage[] }>("/paper-pages", { method: "PUT", body: { pages: next } });
    setPages(r.pages);
  }, []);

  useEffect(() => {
    refreshCatalog();
    reloadModels();
    reloadPages();
    guard(() => api<{ generators: GeneratorInfo[] }>("/generators")).then((r) => r && setGenerators(r.generators));
  }, [refreshCatalog, reloadModels, reloadPages, guard, epoch]);

  return {
    catalog, catalogLoading, refreshCatalog, models, modelsError, tests, testing, testModel, reloadModels,
    generators, pages, savePages, sectionsVersion,
    bumpSections: () => (setSectionsVersion((v) => v + 1), reloadPages()),
  };
}

function readView(): { view: ViewId; arg: string | null } {
  const [v, arg] = window.location.hash.slice(1).split("?")[0].split(":");
  const known = VIEWS.some((x) => x.id === v) || (OTHER_VIEWS as readonly string[]).includes(v);
  return { view: (known ? v : "paper") as ViewId, arg: arg ? decodeURIComponent(arg) : null };
}

export default function App() {
  const [{ view, arg }, setRoute] = useState(readView);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [draft, setDraft] = useState<Config>({});
  const [envDraft, setEnvDraft] = useState<Record<string, string>>({});
  const [editions, setEditions] = useState<EditionInfo[]>([]);
  const [previewKey, setPreviewKey] = useState(0);
  const [needAuth, setNeedAuth] = useState(false);
  const [authEpoch, setAuthEpoch] = useState(0); // bumped after unlocking, so shared data loads again
  const [saving, setSaving] = useState(false);
  const [saveState, setSaveState] = useState<"" | "saving" | "saved" | "error">("");
  const { setColorScheme } = useMantineColorScheme();
  const scheme = useComputedColorScheme("light");
  const [navOpen, nav] = useDisclosure(false);
  const proof = useProofToggle();

  useEffect(() => {
    const on = () => (setRoute(readView()), nav.close());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const go = (v: ViewId, a?: string | null) => {
    window.location.hash = a ? `${v}:${encodeURIComponent(a)}` : v;
  };

  const onAuth = useCallback(() => setNeedAuth(true), []);
  // Any request the server refuses (a wrong or changed admin token) brings back the token prompt.
  useEffect(() => {
    window.addEventListener(AUTH_EVENT, onAuth);
    return () => window.removeEventListener(AUTH_EVENT, onAuth);
  }, [onAuth]);
  const loadEditions = useCallback(async () => {
    const r = await api<{ editions: EditionInfo[] }>("/editions");
    setEditions(r.editions);
  }, []);
  const load = useCallback(async () => {
    try {
      const s = await api<Settings>("/settings");
      setSettings(s);
      setDraft(s.config);
      setEnvDraft({});
      await loadEditions();
      setNeedAuth(false);
    } catch (e) {
      if (e instanceof AuthError) setNeedAuth(true);
      else notifications.show({ color: "proof", title: "Couldn't load settings", message: String(e) });
    }
  }, [loadEditions]);
  useEffect(() => {
    load();
  }, [load]);

  const onBuildFinished = useCallback(() => {
    loadEditions();
    setPreviewKey((k) => k + 1);
  }, [loadEditions]);
  const build = useBuild(onAuth, onBuildFinished, authEpoch);
  const data = useSharedData(onAuth, authEpoch);

  const modelRaw = String(draft.llm?.model ?? "");
  const modelVar = modelRaw.match(/^\$\{([A-Za-z0-9_]+)/)?.[1];
  const defaultModel = modelVar ? envDraft[modelVar] ?? settings?.env[modelVar]?.value ?? "" : modelRaw;
  const shared: Shared = {
    ...data,
    defaultModel,
    roleModel: (role: string) => String(draft.llm?.roles?.[role] || "") || defaultModel,
  };

  const dirty = useMemo(
    () => !!settings && (JSON.stringify(draft) !== JSON.stringify(settings.config) || Object.keys(envDraft).length > 0),
    [settings, draft, envDraft],
  );

  const save = useCallback(async () => {
    setSaving(true);
    setSaveState("saving");
    try {
      const s = await api<Settings>("/settings", { method: "PUT", body: { config: draft, env: envDraft, version: settings?.version } });
      setSettings((prev) => ({ ...s, admin_token_set: prev?.admin_token_set ?? false }));
      setDraft((cur) => (JSON.stringify(cur) === JSON.stringify(draft) ? s.config : cur));
      setEnvDraft((cur) => Object.fromEntries(Object.entries(cur).filter(([k, v]) => envDraft[k] !== v)));
      setSaveState("saved");
    } catch (e) {
      setSaveState("error");
      notifications.show({ color: "proof", title: "Settings not saved", message: String(e) });
      throw e;
    } finally {
      setSaving(false);
    }
  }, [draft, envDraft, settings?.version]);

  // Autosave settings one second after the last change.
  useEffect(() => {
    if (!dirty || saving) return;
    const t = window.setTimeout(() => save().catch(() => {}), 1000);
    return () => window.clearTimeout(t);
  }, [dirty, saving, draft, envDraft, save]);

  const settingsApi: SettingsApi = {
    draft,
    update: (fn) => setDraft((d) => fn(d)),
    saveIfDirty: async () => {
      if (dirty) await save();
    },
    saveState: dirty || saving ? "saving" : saveState,
  };
  const envCtx = useMemo(() => ({
    env: settings?.env ?? {},
    envDraft,
    setEnv: (name: string, value: string) => setEnvDraft((d) => ({ ...d, [name]: value })),
  }), [settings, envDraft]);

  if (view === "control") return <ControlView />;
  if (needAuth) return <AuthGate onSubmit={async (t) => { setToken(t); await load(); setAuthEpoch((n) => n + 1); }} />;
  if (!settings) return <Center h="100vh"><Loader /></Center>;

  const title = (draft.paper?.title as string) || "The Daily Brief";
  const st = build.state;
  const paperView = view === "paper";
  const navCurrent = (id: string) => (view === id || (id === "jobs" && OPS_VIEWS.includes(view)) ? "page" : undefined);
  const baseRaw = String(draft.paper?.base_url || "").replace(/\/$/, "");
  const base = baseRaw && !baseRaw.includes("${") ? baseRaw : window.location.origin;

  const builtAt = st?.finished ? new Date(st.finished * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "";
  const startBuild = () => build.start().catch((e) => notifications.show({ color: "proof", message: String(e) }));
  const drawerNav: ReactNode = (
    <nav className="drawernav" aria-label="Main">
      {VIEWS.map((v) => (
        <a key={v.id} href={`#${v.id}`} aria-current={navCurrent(v.id)}>{v.label}</a>
      ))}
    </nav>
  );

  return (
    <EnvContext.Provider value={envCtx}>
      <AppShell
        header={{ height: 52 }}
        navbar={{ width: 264, breakpoint: paperView ? "md" : "64em", collapsed: { mobile: !navOpen, desktop: !paperView } }}
        aside={paperView ? { width: 420, breakpoint: "lg", collapsed: { desktop: !proof.shown, mobile: true } } : undefined}
        padding={paperView ? 0 : { base: "sm", sm: "lg", lg: "xl" }}
      >
        <AppShell.Header className="shell-header">
          <Group h="100%" px={{ base: "sm", sm: "md" }} gap="sm" wrap="nowrap">
            <Burger opened={navOpen} onClick={nav.toggle} hiddenFrom={paperView ? "md" : undefined} className={paperView ? undefined : "narrow-only"} size="sm" aria-label={navOpen ? "Close menu" : "Open menu"} />
            <Anchor href="#paper" underline="never" c="inherit" className="wordmark" truncate>{title}</Anchor>
            <Group gap={0} wrap="nowrap" h="100%" className="topnav-wrap" style={{ minWidth: 0 }}>
              <nav className="topnav" aria-label="Main">
                {VIEWS.map((v) => (
                  <a key={v.id} href={`#${v.id}`} aria-current={navCurrent(v.id)}>{v.label}</a>
                ))}
              </nav>
            </Group>
            <Group ml="auto" gap="xs" wrap="nowrap">
              {st?.running ? (
                <Group gap={8} wrap="nowrap">
                  <Loader size={14} />
                  <Text size="sm" c="dimmed" className="roomy-only">Building{st.only ? ` ${st.only.join(", ")}` : ""}</Text>
                </Group>
              ) : st?.error ? (
                <Tooltip label={st.error} multiline w={320}>
                  <Group gap={6} wrap="nowrap"><span className="dot" data-tone="bad" /><Text size="sm" c="proof" className="roomy-only">Last build failed</Text></Group>
                </Tooltip>
              ) : builtAt ? (
                <Text size="sm" c="dimmed" visibleFrom="xl" className="tnum">Built {builtAt}</Text>
              ) : null}
              <Button className="build-full" size="sm" leftSection={<IconPlayerPlay size={15} />} disabled={!!st?.running} onClick={startBuild}>
                Build paper
              </Button>
              <Tooltip label="Build paper">
                <ActionIcon className="build-icon" size="lg" variant="filled" aria-label="Build paper" disabled={!!st?.running} onClick={startBuild}>
                  <IconPlayerPlay size={17} />
                </ActionIcon>
              </Tooltip>
              <Tooltip label="Open the paper in a new tab">
                <ActionIcon component="a" href="/" target="_blank" size="lg" variant="subtle" color="pencil" aria-label="Open the paper">
                  <IconExternalLink size={18} />
                </ActionIcon>
              </Tooltip>
              <Tooltip label={scheme === "dark" ? "Light mode" : "Dark mode"}>
                <ActionIcon size="lg" variant="subtle" color="pencil" aria-label="Switch light or dark"
                            onClick={() => setColorScheme(scheme === "dark" ? "light" : "dark")}>
                  {scheme === "dark" ? <IconSun size={18} /> : <IconMoon size={18} />}
                </ActionIcon>
              </Tooltip>
            </Group>
          </Group>
        </AppShell.Header>

        {paperView ? (
          <PaperView
            build={build} shared={shared} previewKey={previewKey} editions={editions} proof={proof} navTop={drawerNav} closeNav={nav.close}
            openHistory={(path) => go("history", path)} selected={arg}
            onSelect={(slug) => window.history.replaceState(null, "", `#paper:${encodeURIComponent(slug)}`)}
          />
        ) : (
          <>
            <AppShell.Navbar className="shell-side">{drawerNav}</AppShell.Navbar>
            <AppShell.Main>
              {view === "preview" && <PreviewView editions={editions} build={build} previewKey={previewKey} />}
              {view === "ask" && <AskView shared={shared} onChanged={() => (data.bumpSections(), load())} build={build} />}
              {view === "travel" && <TravelView />}
              {view === "research" && <ResearchView />}
              {view === "sources" && <SourcesView s={settingsApi} shared={shared} />}
              {view === "models" && <ModelsView s={settingsApi} shared={shared} roles={settings.roles ?? {}} />}
              {view === "history" && <HistoryView path={arg} onClearPath={() => go("history")} onRestored={() => (load(), data.bumpSections())} />}
              {view === "settings" && <SettingsView s={settingsApi} />}
              {view === "inbox" && <InboxView base={base} />}
              {view === "jobs" && <JobsView />}
              {view === "health" && <HealthView />}
              {view === "backups" && <BackupsView onRestored={() => (load(), data.bumpSections())} />}
              {view === "alerts" && <AlertsView s={settingsApi} />}
              {view === "remote" && <RemoteView base={base} onSignOut={() => setNeedAuth(true)} />}
            </AppShell.Main>
          </>
        )}
      </AppShell>
    </EnvContext.Provider>
  );
}

function AuthGate({ onSubmit }: { onSubmit: (t: string) => Promise<void> }) {
  const [t, setT] = useState("");
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    setBusy(true);
    await onSubmit(t.trim());
    setTried(true); // still showing: the server didn't take it
    setBusy(false);
  };
  return (
    <Center h="100vh" p="md">
      <form onSubmit={(e) => (e.preventDefault(), t.trim() && submit())} className="leaf gate">
        <Stack>
          <Title order={2}>Unlock the editor</Title>
          <Text c="dimmed" size="sm">
            This server has an admin token: ADMIN_TOKEN in the .env file beside the paper's settings. This browser
            remembers it once it works.
          </Text>
          <PasswordInput label="Admin token" value={t} onChange={(e) => (setT(e.currentTarget.value), setTried(false))} autoFocus
                         error={tried ? "That token didn't work. Check for a missing character or a stray space." : undefined} />
          <Group justify="space-between" align="center">
            <Button type="submit" loading={busy} disabled={!t.trim()}>Unlock</Button>
            <Anchor href="#control" size="sm">Phone controls</Anchor>
          </Group>
        </Stack>
      </form>
    </Center>
  );
}
