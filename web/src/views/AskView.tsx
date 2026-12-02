import { useEffect, useRef, useState } from "react";
import { Anchor, Box, Button, Group, Loader, Stack, Text, Textarea, Title, UnstyledButton, Collapse } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconArrowBackUp, IconChevronRight, IconSend, IconTool } from "@tabler/icons-react";
import { api, type ChatMessage, type ChatStep } from "../api";
import type { BuildApi, Shared } from "../App";

const KEY = "kindle-update.ask";
const load = (): ChatMessage[] => {
  try {
    return JSON.parse(localStorage.getItem(KEY) || "[]");
  } catch {
    return [];
  }
};
const store = (m: ChatMessage[]) => {
  try {
    localStorage.setItem(KEY, JSON.stringify(m.slice(-40)));
  } catch {
    /* storage unavailable: the conversation lasts for this page */
  }
};

const STARTERS = [
  "What's in today's paper that I should deal with first?",
  "Add the Eagles to my sports teams",
  "Make the Work section shorter: only what needs me today",
  "Where does the paper think I'll be next week?",
];

const VERB: Record<string, string> = {
  read_paper: "Read the paper", list_sections: "Listed sections", get_section: "Opened a section",
  list_pages: "Listed pages", list_generators: "Checked generators", list_data_tools: "Checked available tools",
  update_section: "Changed a section", create_section: "Added a section", delete_section: "Deleted a section",
  set_pages: "Changed the pages", run_sections: "Started a rebuild", build_status: "Checked the build",
  get_itinerary: "Read the itinerary", update_stay: "Changed a stay", scan_travel: "Scanned the calendar",
  list_history: "Read the history", restore_version: "Restored a version",
};

export default function AskView({ shared, onChanged, build }: { shared: Shared; onChanged: () => void; build: BuildApi }) {
  const [messages, setMessages] = useState<ChatMessage[]>(load);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    store(messages);
    end.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [messages]);

  async function send(text: string) {
    const t = text.trim();
    if (!t || busy) return;
    const next: ChatMessage[] = [...messages, { role: "user", content: t }];
    setMessages(next);
    setInput("");
    setBusy(true);
    try {
      const r = await api<{ reply: string; steps: ChatStep[]; changed: boolean }>("/chat", {
        method: "POST",
        body: { messages: next.filter((m) => !m.error).map(({ role, content }) => ({ role, content })) },
      });
      setMessages([...next, { role: "assistant", content: r.reply, steps: r.steps }]);
      if (r.changed) {
        onChanged();
        notifications.show({ title: "The paper was changed", message: "Saved and recorded in History, where you can undo it." });
      }
    } catch (e) {
      setMessages([...next, { role: "assistant", content: String(e), error: true }]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Stack maw={760} mx="auto" gap="xl" pb={180}>
      <div>
        <Title order={1}>Ask the editor</Title>
        <Text c="dimmed" mt={6} className="measure">
          An assistant that reads your paper and changes it for you: sections, pages, teams, feeds, travel. Every change
          is saved to History. It uses {shared.roleModel("designer") || "your default model"}.
        </Text>
      </div>

      {messages.length === 0 && (
        <Stack gap={8}>
          <Text size="sm" c="dimmed">Try one of these</Text>
          {STARTERS.map((s) => (
            <UnstyledButton key={s} className="starter" onClick={() => send(s)}>
              <Text size="sm">{s}</Text>
            </UnstyledButton>
          ))}
        </Stack>
      )}

      {messages.map((m, i) => m.role === "user" ? (
        <Box key={i} className="turn turn-user" aria-label="You"><Text>{m.content}</Text></Box>
      ) : (
        <Box key={i} className="turn">
          <Text size="sm" fw={600} c="slate" mb={6}>Editor</Text>
          {m.steps && m.steps.length > 0 && <Steps steps={m.steps} />}
          <Text className="turn-reply" c={m.error ? "proof" : undefined}>{m.content}</Text>
        </Box>
      ))}
      {busy && <Group gap="xs"><Loader size="xs" /><Text size="sm" c="dimmed">Working on it</Text></Group>}
      <div ref={end} />

      <Box pos="fixed" bottom={0} left={0} right={0} pb="md" pt="xl" px={{ base: "sm", sm: "lg" }} style={{ background: "linear-gradient(transparent, var(--desk) 40%)" }}>
        <Stack maw={760} mx="auto" gap={8}>
          <Group align="flex-end" wrap="nowrap" gap="xs" className="composer">
            <Textarea style={{ flex: 1 }} autosize minRows={1} maxRows={6} placeholder="Ask for a change, or ask about today's paper"
                      aria-label="Message to the editor" value={input} onChange={(e) => setInput(e.currentTarget.value)} disabled={busy}
                      onKeyDown={(e) => e.key === "Enter" && !e.shiftKey && (e.preventDefault(), send(input))} />
            <Button leftSection={<IconSend size={15} />} onClick={() => send(input)} disabled={!input.trim() || busy}>Send</Button>
          </Group>
          <Group justify="space-between" px="xs">
            <Text size="xs" c="dimmed">Enter sends, Shift+Enter for a new line.{build.state?.running ? " A build is running." : ""}</Text>
            {messages.length > 0 && (
              <Anchor size="xs" c="dimmed" component="button" onClick={() => setMessages([])}>
                <Group gap={4}><IconArrowBackUp size={12} />Start over</Group>
              </Anchor>
            )}
          </Group>
        </Stack>
      </Box>
    </Stack>
  );
}

function Steps({ steps }: { steps: ChatStep[] }) {
  const [open, setOpen] = useState(false);
  const changes = steps.filter((s) => /^(update|create|delete|set|restore|scan)_/.test(s.tool));
  return (
    <Box mb={8}>
      <UnstyledButton onClick={() => setOpen((o) => !o)}>
        <Group gap={6}>
          <IconChevronRight size={14} style={{ transform: open ? "rotate(90deg)" : undefined, transition: "transform 120ms" }} />
          <Text size="xs" c="dimmed">
            {steps.length} step{steps.length > 1 ? "s" : ""}{changes.length ? `, ${changes.length} change${changes.length > 1 ? "s" : ""}` : ""}
          </Text>
        </Group>
      </UnstyledButton>
      <Collapse in={open}>
        <Stack gap={4} mt={6} pl={20}>
          {steps.map((s, i) => (
            <Group key={i} gap={8} wrap="nowrap" align="flex-start">
              <IconTool size={13} style={{ marginTop: 3, flex: "none" }} color={s.ok ? "var(--pencil)" : "var(--proof)"} />
              <div>
                <Text size="xs">{VERB[s.tool] ?? s.tool}{s.ok ? "" : ", failed"}</Text>
                <Text size="xs" c="dimmed" ff="monospace" lineClamp={2}>{JSON.stringify(s.args)}</Text>
              </div>
            </Group>
          ))}
        </Stack>
      </Collapse>
    </Box>
  );
}
