import { useCallback, useEffect, useRef, useState } from "react";
import { Anchor, Button, Group, Loader, PasswordInput, Stack, Text, Title } from "@mantine/core";
import { IconBook, IconCalendarSearch, IconDownload, IconFileTypePdf, IconPlayerPlay, IconSend } from "@tabler/icons-react";
import { api, AuthError, getToken, type ControlStatus } from "../api";
import { RunStatus, when } from "../ui/ops";

const JOB_TOKEN_KEY = "kindle-update.job-token";
const BUTTONS: Record<string, { label: string; icon: typeof IconPlayerPlay }> = {
  build: { label: "Build the paper", icon: IconPlayerPlay },
  send: { label: "Send to Kindle", icon: IconSend },
  travel_scan: { label: "Scan travel", icon: IconCalendarSearch },
};

/** A job token from the address (#control?token=kut_…), else one saved on this phone, else the admin token. */
function initialToken(): string {
  const fromHash = new URLSearchParams(window.location.hash.split("?")[1] || "").get("token");
  const fromQuery = new URLSearchParams(window.location.search).get("token");
  const given = fromHash || fromQuery;
  try {
    if (given) localStorage.setItem(JOB_TOKEN_KEY, given);
    return given || localStorage.getItem(JOB_TOKEN_KEY) || getToken();
  } catch {
    return given || getToken();
  }
}

function since(started: number): string {
  const m = Math.floor((Date.now() / 1000 - started) / 60);
  return m < 1 ? "just now" : m === 1 ? "a minute ago" : `${m} minutes ago`;
}

/** The phone page: big buttons, the latest edition, and what is running. Works with a job token. */
export default function ControlView() {
  const [token, setTokenState] = useState(initialToken);
  const [status, setStatus] = useState<ControlStatus | null>(null);
  const [locked, setLocked] = useState(false);
  const [pasted, setPasted] = useState("");
  const [message, setMessage] = useState<{ text: string; bad?: boolean } | null>(null);
  const [starting, setStarting] = useState("");
  const timer = useRef<number>();

  const load = useCallback(async () => {
    window.clearTimeout(timer.current);
    try {
      const s = await api<ControlStatus>("/jobs/status", { token });
      setStatus(s);
      setLocked(false);
      timer.current = window.setTimeout(load, s.jobs.some((j) => j.running) ? 2500 : 30000);
    } catch (e) {
      if (e instanceof AuthError) setLocked(true);
      else timer.current = window.setTimeout(load, 10000);
    }
  }, [token]);
  useEffect(() => {
    load();
    const wake = () => document.visibilityState === "visible" && load();
    document.addEventListener("visibilitychange", wake);
    return () => (window.clearTimeout(timer.current), document.removeEventListener("visibilitychange", wake));
  }, [load]);

  async function run(name: string) {
    setStarting(name);
    setMessage(null);
    try {
      const r = await api<{ message?: string }>(`/jobs/${name}/run`, { method: "POST", token });
      setMessage({ text: r.message || "Started." });
    } catch (e) {
      setMessage({ text: e instanceof AuthError ? "This token can't start that." : String(e).replace(/^Error: /, ""), bad: true });
    } finally {
      setStarting("");
      load();
    }
  }

  function saveToken(t: string) {
    try {
      localStorage.setItem(JOB_TOKEN_KEY, t);
    } catch {
      /* this visit only */
    }
    setTokenState(t);
  }

  const ed = status?.edition;
  const jobs = (status?.jobs ?? []).filter((j) => BUTTONS[j.name]);
  return (
    <main className="control">
      <div className="control-head">
        <Title order={1} fz="1.4rem">{status?.title || "The paper"}</Title>
        <Text c="dimmed" size="sm" mt={2}>{new Date().toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" })}</Text>
      </div>

      <div className="leaf">
        {locked ? (
          <form className="control-sec" onSubmit={(e) => (e.preventDefault(), pasted.trim() && saveToken(pasted.trim()))}>
            <Stack>
              <Title order={2}>A token is needed</Title>
              <Text size="sm" c="dimmed">
                Make a job token in the editor (Operations, then Remote access) and paste it here. Or open the control link it
                gives you, and bookmark that.
              </Text>
              <PasswordInput label="Job token" placeholder="kut_" value={pasted} onChange={(e) => setPasted(e.currentTarget.value)} autoFocus />
              <Button type="submit" size="md" disabled={!pasted.trim()}>Continue</Button>
            </Stack>
          </form>
        ) : !status ? (
          <Group justify="center" py="xl"><Loader /></Group>
        ) : (
          <>
            <Stack gap={6} className="control-sec">
              <Text size="sm" c="dimmed">
                {ed ? `Latest edition, ${new Date(ed.date + "T12:00").toLocaleDateString([], { weekday: "long", month: "short", day: "numeric" })}` : "No edition yet"}
              </Text>
              {ed?.headline && <Text ff="Literata, Georgia, serif" fw={600} fz="1.15rem" lh={1.35}>{ed.headline}</Text>}
              {ed && (
                <Group gap="xs" mt={6} grow>
                  {ed.files.html && <Button component="a" href={ed.files.html} variant="default" leftSection={<IconBook size={16} />}>Read</Button>}
                  {ed.files.epub && <Button component="a" href={ed.files.epub} variant="default" leftSection={<IconDownload size={16} />}>EPUB</Button>}
                  {ed.files.pdf && <Button component="a" href={ed.files.pdf} variant="default" leftSection={<IconFileTypePdf size={16} />}>PDF</Button>}
                </Group>
              )}
            </Stack>

            {jobs.length === 0 && <Text size="sm" c="dimmed" className="control-sec">This token can't start any of these jobs.</Text>}
            {jobs.map((j) => {
              const B = BUTTONS[j.name];
              const busy = !!j.running || starting === j.name;
              return (
                <Stack key={j.name} gap={8} className="control-sec">
                  <Button className="control-run" fullWidth variant={j.name === "build" ? "filled" : "default"}
                          leftSection={busy ? <Loader size={18} color={j.name === "build" ? "white" : undefined} /> : <B.icon size={20} />}
                          disabled={busy} onClick={() => run(j.name)}>
                    {busy ? `${B.label}: running` : B.label}
                  </Button>
                  <Text size="sm" c="dimmed" ta="center" component="div">
                    {j.running ? (
                      <Group gap={8} justify="center" wrap="nowrap">
                        <RunStatus status="running" /><span>started {since(j.running.started)}</span>
                      </Group>
                    ) : j.last ? (
                      <Group gap={8} justify="center" wrap="wrap">
                        <RunStatus status={j.last.status} />
                        <span className="tnum">{when(j.last.finished_at || j.last.started_at)}</span>
                      </Group>
                    ) : "Not run yet"}
                  </Text>
                  {j.running?.line && <Text size="xs" c="dimmed" ff="monospace" ta="center" lineClamp={2}>{j.running.line}</Text>}
                  {!j.running && j.last?.status === "error" && j.last.error && <Text size="xs" c="proof" ta="center" lineClamp={3}>{j.last.error}</Text>}
                </Stack>
              );
            })}
            {message && <Text size="sm" ta="center" c={message.bad ? "proof" : undefined} role="status" className="control-sec">{message.text}</Text>}
          </>
        )}
      </div>

      {status?.access === "admin" && (
        <Text ta="center" mt="lg" size="sm"><Anchor href="#paper">Open the editor</Anchor></Text>
      )}
    </main>
  );
}
