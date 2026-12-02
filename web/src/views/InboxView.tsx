import { useCallback, useEffect, useMemo, useState } from "react";
import { ActionIcon, Anchor, Box, Button, Group, Loader, Stack, Text, TextInput, Title, Tooltip } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconPlus, IconTrash } from "@tabler/icons-react";
import { api, type Clipping, type Highlight } from "../api";
import { when } from "../ui/ops";

const day = (d: string) => new Date(d + "T12:00").toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });

export default function InboxView({ base }: { base: string }) {
  const [clips, setClips] = useState<Clipping[] | null>(null);
  const [highlights, setHighlights] = useState<Highlight[] | null>(null);
  const [url, setUrl] = useState("");
  const [note, setNote] = useState("");
  const [adding, setAdding] = useState(false);

  const load = useCallback(async () => {
    const [c, h] = await Promise.all([api<{ clippings: Clipping[] }>("/clippings"), api<{ highlights: Highlight[] }>("/highlights")]);
    setClips(c.clippings);
    setHighlights(h.highlights);
  }, []);
  useEffect(() => {
    load().catch(() => {});
  }, [load]);

  async function add() {
    setAdding(true);
    try {
      const r = await api<Clipping & { message: string }>("/clippings", { method: "POST", body: { url: url.trim(), note: note.trim() } });
      notifications.show({ title: "Saved for later", message: r.message });
      setUrl("");
      setNote("");
      await load();
    } catch (e) {
      notifications.show({ color: "proof", title: "Not saved", message: String(e).replace(/^Error: /, "") });
    } finally {
      setAdding(false);
    }
  }

  async function remove(c: Clipping) {
    if (!confirm(`Remove “${c.title || c.url}”?`)) return;
    try {
      await api(`/clippings/${c.id}`, { method: "DELETE" });
      setClips((cs) => cs?.filter((x) => x.id !== c.id) ?? null);
    } catch (e) {
      notifications.show({ color: "proof", title: "Not removed", message: String(e) });
    }
  }

  const books = useMemo(() => {
    const m = new Map<string, Highlight[]>();
    for (const h of highlights ?? []) m.set(h.book_title || "Untitled", [...(m.get(h.book_title || "Untitled") ?? []), h]);
    return [...m.entries()];
  }, [highlights]);
  const waiting = clips?.filter((c) => c.status === "pending").length ?? 0;

  return (
    <div className="page" style={{ maxWidth: 960 }}>
      <div className="page-head">
        <Title order={1}>Inbox</Title>
        <Text c="dimmed" mt={6} className="measure">
          Articles you saved to read in the paper, and the passages you highlighted on your e-reader.
        </Text>
      </div>

      <div className="leaf">
        <section className="group">
          <div>
            <h2 className="group-title">Read later</h2>
            <p className="group-note">
              The paper's Read later section prints the oldest waiting articles first. Save from your
              phone's share sheet with a link from Remote access.
            </p>
          </div>
          <Stack gap="md">
            <form onSubmit={(e) => (e.preventDefault(), url.trim() && add())}>
              <Group align="flex-end" gap="sm" wrap="wrap">
                <TextInput label="Article address" placeholder="https://" value={url} onChange={(e) => setUrl(e.currentTarget.value)} style={{ flex: "2 1 260px" }} />
                <TextInput label="Note" placeholder="Optional" value={note} onChange={(e) => setNote(e.currentTarget.value)} style={{ flex: "1 1 160px" }} />
                <Button type="submit" variant="default" leftSection={adding ? <Loader size={14} /> : <IconPlus size={16} />} disabled={adding || !url.trim()}>Save</Button>
              </Group>
            </form>
            {!clips ? <Loader /> : clips.length === 0 ? (
              <Text size="sm" c="dimmed">Nothing saved yet.</Text>
            ) : (
              <>
                <Text size="sm" c="dimmed">{waiting ? `${waiting} waiting for the paper.` : "Everything saved has been printed."}</Text>
                <div className="rows">
                  {clips.map((c) => (
                    <div key={c.id} className="row">
                      <Box style={{ minWidth: 0 }}>
                        <Anchor href={c.url} target="_blank" rel="noreferrer" c="inherit" fw={500} style={{ overflowWrap: "anywhere" }}>{c.title || c.url}</Anchor>
                        {c.note && <Text size="sm" fs="italic">{c.note}</Text>}
                        <Group gap={7} wrap="wrap" mt={2}>
                          <span className="dot" data-tone={c.status === "delivered" ? "ok" : undefined} />
                          <Text className="row-meta">
                            {c.status === "delivered" && c.delivered_on ? `Printed ${day(c.delivered_on)}` : "Waiting"}
                            {c.site ? `, ${c.site}` : ""}{c.words ? `, ${c.words.toLocaleString()} words` : ""}. Saved {when(c.added_at)}.
                          </Text>
                        </Group>
                        {c.error && <Text size="xs" c="proof" mt={2}>Couldn't read the article: {c.error}</Text>}
                      </Box>
                      <Tooltip label="Remove">
                        <ActionIcon variant="subtle" color="pencil" aria-label={`Remove ${c.title || c.url}`} onClick={() => remove(c)}><IconTrash size={16} /></ActionIcon>
                      </Tooltip>
                    </div>
                  ))}
                </div>
              </>
            )}
          </Stack>
        </section>

        <section className="group">
          <div>
            <h2 className="group-title">Highlights</h2>
            <p className="group-note">
              From KOReader or any app that sends highlights to a Readwise-style address. Point it at <Text span ff="monospace" size="xs" style={{ overflowWrap: "anywhere" }}>{base}/api/v2/highlights</Text> with a job token.
            </p>
          </div>
          {!highlights ? <Loader /> : books.length === 0 ? (
            <Text size="sm" c="dimmed">No highlights yet.</Text>
          ) : (
            <Stack gap="xl">
              {books.map(([book, hs]) => (
                <Box key={book} component="section" aria-label={book}>
                  <Text fw={600} ff="Literata, Georgia, serif">{book}</Text>
                  {hs[0].author && <Text size="sm" c="dimmed">{hs[0].author}</Text>}
                  <Stack gap="md" mt="sm">
                    {hs.map((h) => (
                      <Box key={h.id} pl="md" style={{ borderLeft: "2px solid var(--rule)" }}>
                        <p className="quote">{h.text}</p>
                        {h.note && <Text size="sm" mt={4}>{h.note}</Text>}
                        <Text size="xs" c="dimmed" mt={4}>
                          {[h.location && `Location ${h.location}`, h.highlighted_at && when(h.highlighted_at)].filter(Boolean).join(", ")}
                        </Text>
                      </Box>
                    ))}
                  </Stack>
                </Box>
              ))}
            </Stack>
          )}
        </section>
      </div>
    </div>
  );
}
