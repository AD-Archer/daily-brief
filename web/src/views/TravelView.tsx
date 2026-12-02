import { useCallback, useEffect, useState } from "react";
import { ActionIcon, Badge, Button, Group, Loader, Stack, Table, Text, TextInput, Title, Tooltip } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconCalendarSearch, IconCheck, IconPlus, IconRestore, IconTrash, IconX } from "@tabler/icons-react";
import { api, type Itinerary, type Stay } from "../api";

const STATUS: Record<Stay["status"], { label: string; color: string }> = {
  detected: { label: "Needs a look", color: "highlighter" },
  confirmed: { label: "Confirmed", color: "ink" },
  edited: { label: "Edited by you", color: "ink" },
  dismissed: { label: "Ignored", color: "graphite" },
};

const fmt = (d: string) => (d ? new Date(d + "T12:00").toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" }) : "");

export default function TravelView() {
  const [data, setData] = useState<Itinerary | null>(null);
  const [scanning, setScanning] = useState(false);
  const [adding, setAdding] = useState({ place: "", from: "", to: "" });

  const load = useCallback(async () => setData(await api<Itinerary>("/travel")), []);
  useEffect(() => {
    load();
  }, [load]);

  async function change(id: string | null, body: Record<string, unknown>) {
    try {
      const r = await api<Itinerary>("/travel/stay", { method: "PUT", body: { id, ...body } });
      setData((d) => ({ ...(d ?? {}), ...r }));
    } catch (e) {
      notifications.show({ color: "proof", title: "Not saved", message: String(e) });
    }
  }

  async function scan() {
    setScanning(true);
    try {
      const r = await api<{ detected: number }>("/travel/scan", { method: "POST" });
      await load();
      notifications.show({ title: "Calendar scanned", message: r.detected ? `${r.detected} new trip${r.detected > 1 ? "s" : ""} to look over.` : "Nothing new." });
    } catch (e) {
      notifications.show({ color: "proof", title: "Couldn't read your calendar", message: String(e) });
    } finally {
      setScanning(false);
    }
  }

  const today = new Date().toISOString().slice(0, 10);
  const stays = (data?.stays ?? []).filter((s) => s.to >= today || s.status === "detected");
  const review = stays.filter((s) => s.status === "detected").length;

  return (
    <Stack maw={980} gap="lg">
      <Group justify="space-between" align="flex-end">
        <div>
          <Title order={1}>Where you'll be</Title>
          <Text c="dimmed" mt={6} className="measure">
            Read from your calendar every week: flights, hotels, trips and events in other cities. Weather follows this list.
            Confirm what's right, fix what isn't, and ignore what doesn't count.
          </Text>
        </div>
        <Button variant="default" leftSection={scanning ? <Loader size={14} /> : <IconCalendarSearch size={16} />} disabled={scanning} onClick={scan}>
          {scanning ? "Reading calendar" : "Scan calendar now"}
        </Button>
      </Group>
      <Text size="sm" c="dimmed">
        {data?.last_scan ? `Last scanned ${new Date(data.last_scan).toLocaleString(undefined, { weekday: "long", hour: "numeric", minute: "2-digit" })}.` : "Not scanned yet."}
        {data?.schedule ? ` Scans automatically every ${data.schedule.replace(/^(\w+) /, (_, d) => d[0].toUpperCase() + d.slice(1) + " at ")}.` : ""}
        {review ? ` ${review} trip${review > 1 ? "s" : ""} need${review > 1 ? "" : "s"} a look.` : ""}
      </Text>

      {!data ? <Loader /> : (
        <Table verticalSpacing="sm" highlightOnHover={false} style={{ background: "var(--sheet)", borderRadius: 6 }} withTableBorder>
          <Table.Thead>
            <Table.Tr><Table.Th w={150}>From</Table.Th><Table.Th w={150}>To</Table.Th><Table.Th>Place</Table.Th><Table.Th>Why</Table.Th><Table.Th w={130}>Status</Table.Th><Table.Th w={110} /></Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {stays.length === 0 && (
              <Table.Tr><Table.Td colSpan={6}><Text size="sm" c="dimmed">No trips found. Scan the calendar, or add one below.</Text></Table.Td></Table.Tr>
            )}
            {stays.map((s) => (
              <Table.Tr key={s.id} className={s.status === "detected" ? "needs-review" : undefined} style={{ opacity: s.status === "dismissed" ? 0.55 : 1 }}>
                <Table.Td><TextInput type="date" size="xs" aria-label="From" defaultValue={s.from} onBlur={(e) => e.currentTarget.value !== s.from && change(s.id, { from: e.currentTarget.value })} /></Table.Td>
                <Table.Td><TextInput type="date" size="xs" aria-label="To" defaultValue={s.to} onBlur={(e) => e.currentTarget.value !== s.to && change(s.id, { to: e.currentTarget.value })} /></Table.Td>
                <Table.Td><TextInput size="xs" aria-label="Place" defaultValue={s.place} onBlur={(e) => e.currentTarget.value.trim() && e.currentTarget.value !== s.place && change(s.id, { place: e.currentTarget.value.trim() })} /></Table.Td>
                <Table.Td><Text size="xs" c="dimmed" lineClamp={2}>{s.source}</Text><Text size="xs" c="dimmed">{fmt(s.from)} to {fmt(s.to)}</Text></Table.Td>
                <Table.Td><Badge color={s.status === "detected" ? "highlighter.4" : STATUS[s.status].color} variant={s.status === "detected" ? "filled" : "light"} tt="none">{STATUS[s.status].label}</Badge></Table.Td>
                <Table.Td>
                  <Group gap={2} justify="flex-end" wrap="nowrap">
                    {s.status !== "confirmed" && s.status !== "dismissed" && (
                      <Tooltip label="Confirm"><ActionIcon variant="subtle" aria-label="Confirm" onClick={() => change(s.id, { status: "confirmed" })}><IconCheck size={16} /></ActionIcon></Tooltip>
                    )}
                    {s.status === "dismissed" ? (
                      <Tooltip label="Count it again"><ActionIcon variant="subtle" color="graphite" aria-label="Count it again" onClick={() => change(s.id, { status: "confirmed" })}><IconRestore size={16} /></ActionIcon></Tooltip>
                    ) : (
                      <Tooltip label="Ignore this one"><ActionIcon variant="subtle" color="graphite" aria-label="Ignore" onClick={() => change(s.id, { status: "dismissed" })}><IconX size={16} /></ActionIcon></Tooltip>
                    )}
                    <Tooltip label="Delete"><ActionIcon variant="subtle" color="proof" aria-label="Delete" onClick={() => change(s.id, { delete: true })}><IconTrash size={16} /></ActionIcon></Tooltip>
                  </Group>
                </Table.Td>
              </Table.Tr>
            ))}
            <Table.Tr>
              <Table.Td><TextInput type="date" size="xs" aria-label="New stay from" value={adding.from} onChange={(e) => setAdding({ ...adding, from: e.currentTarget.value })} /></Table.Td>
              <Table.Td><TextInput type="date" size="xs" aria-label="New stay to" value={adding.to} onChange={(e) => setAdding({ ...adding, to: e.currentTarget.value })} /></Table.Td>
              <Table.Td><TextInput size="xs" placeholder="City, Region" aria-label="New stay place" value={adding.place} onChange={(e) => setAdding({ ...adding, place: e.currentTarget.value })} /></Table.Td>
              <Table.Td colSpan={3}>
                <Button size="xs" variant="default" leftSection={<IconPlus size={14} />} disabled={!adding.place.trim() || !adding.from}
                        onClick={() => change(null, { place: adding.place.trim(), from: adding.from, to: adding.to || adding.from }).then(() => setAdding({ place: "", from: "", to: "" }))}>
                  Add a stay the calendar missed
                </Button>
              </Table.Td>
            </Table.Tr>
          </Table.Tbody>
        </Table>
      )}
    </Stack>
  );
}
