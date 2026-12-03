import { useEffect, useState } from "react";
import { Box, Button, Collapse, Group, SegmentedControl, Select, Stack, Text, Title } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconDownload, IconMail, IconTerminal2 } from "@tabler/icons-react";
import { api, type EditionInfo } from "../api";
import type { BuildApi } from "../App";

const SIZES = { kindle: [430, 600], paperwhite: [520, 700], phone: [390, 760], wide: [960, 760] } as const;

export default function PreviewView({ editions, build, previewKey }: { editions: EditionInfo[]; build: BuildApi; previewKey: number }) {
  const [date, setDate] = useState<string | null>(null);
  const [mode, setMode] = useState("kindle");
  const [size, setSize] = useState<keyof typeof SIZES>("kindle");
  const [log, setLog] = useState(false);
  useEffect(() => {
    if (editions.length && (!date || previewKey)) setDate(editions[0].id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editions, previewKey]);
  useEffect(() => {
    if (build.state?.running) setLog(true);
  }, [build.state?.running]);
  const ed = editions.find((e) => e.id === date);
  const [w, h] = SIZES[size];

  async function send() {
    const r = await api<{ ok: boolean; error?: string; date?: string }>("/send", { method: "POST", body: { date } });
    notifications.show(r.ok ? { title: "Sent to your Kindle", message: `The ${r.date} edition is on its way.` }
                            : { color: "proof", title: "Not sent", message: r.error });
  }

  return (
    <Stack gap="lg" maw={1180} mx="auto">
      <Group justify="space-between" align="flex-end" gap="md">
        <div style={{ minWidth: 0, flex: "1 1 360px" }}>
          <Title order={1} className="measure">{ed?.headline ?? "No edition yet"}</Title>
          {ed?.dek && <Text c="dimmed" mt={8} className="measure">{ed.dek}</Text>}
        </div>
        <Group gap="xs">
          <Select w={170} size="sm" aria-label="Edition" value={date} onChange={setDate} data={editions.map((e) => ({ value: e.id, label: e.version > 1 ? `${e.date} (${e.version})` : e.date }))} allowDeselect={false} />
          {date && <Button component="a" href={`/editions/${date}.epub`} variant="default" leftSection={<IconDownload size={15} />}>EPUB</Button>}
          <Button variant="default" leftSection={<IconMail size={15} />} disabled={!date} onClick={send}>Send to Kindle</Button>
        </Group>
      </Group>
      {ed && ed.notes.length > 0 && (
        <Text size="sm" c="dimmed" className="measure">Press notes: {ed.notes.join(" ")}</Text>
      )}
      <div className="toolbar">
        <SegmentedControl value={mode} onChange={setMode} data={[{ value: "kindle", label: "E-reader" }, { value: "web", label: "Web page" }]} />
        <SegmentedControl value={size} onChange={(v) => setSize(v as keyof typeof SIZES)}
                          data={[{ value: "kindle", label: "Kindle" }, { value: "paperwhite", label: "Paperwhite" }, { value: "phone", label: "Phone" }, { value: "wide", label: "Wide" }]} />
        <Button variant="subtle" color="pencil" ml="auto" leftSection={<IconTerminal2 size={15} />} onClick={() => setLog((l) => !l)}>{log ? "Hide build log" : "Build log"}</Button>
      </div>
      <Collapse in={log}>
        <Box className="well" p="md" mah={260} style={{ overflow: "auto" }}>
          <Text size="xs" ff="monospace" style={{ whiteSpace: "pre-wrap" }}>{build.state?.log.join("\n") || "No build output yet."}</Text>
        </Box>
      </Collapse>
      {date ? (
        <div className="proof-wrap">
          <div className={`proof ${mode === "web" ? "web" : ""}`}>
            <iframe key={`${date}-${mode}-${previewKey}`} width={w} height={h} title="The paper"
                    src={`/editions/${date}${mode === "kindle" ? ".kindle" : ""}.html?v=${previewKey}`} />
          </div>
        </div>
      ) : <Text c="dimmed">Build the paper to see it here.</Text>}
    </Stack>
  );
}
