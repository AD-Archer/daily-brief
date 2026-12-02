import { useCallback, useEffect, useState } from "react";
import { ActionIcon, Button, Group, Loader, Text, TextInput, Title, Tooltip } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconCalendarSearch, IconCheck, IconPlus, IconRestore, IconTrash, IconX } from "@tabler/icons-react";
import { api, type Itinerary, type Stay } from "../api";

const STATUS: Record<Stay["status"], { label: string }> = {
  detected: { label: "Needs a look" },
  confirmed: { label: "Confirmed" },
  edited: { label: "Edited by you" },
  dismissed: { label: "Ignored" },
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

  const STATUS_TONE: Record<Stay["status"], string> = { detected: "look", confirmed: "ok", edited: "ok", dismissed: "" };

  return (
    <div className="page" style={{ maxWidth: 1080 }}>
      <Group className="page-head" justify="space-between" align="flex-end" gap="md">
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

      <div className="leaf">
        <Text size="sm" c="dimmed" mb="lg">
          {data?.last_scan ? `Last scanned ${new Date(data.last_scan).toLocaleString(undefined, { weekday: "long", hour: "numeric", minute: "2-digit" })}.` : "Not scanned yet."}
          {data?.schedule ? ` Scans automatically every ${data.schedule.replace(/^(\w+) /, (_, d) => d[0].toUpperCase() + d.slice(1) + " at ")}.` : ""}
          {review ? ` ${review} trip${review > 1 ? "s" : ""} need${review > 1 ? "" : "s"} a look.` : ""}
        </Text>

        {!data ? <Loader /> : (
          <div className="stays" role="list">
            <div className="stay stay-head" aria-hidden>
              <span>From</span><span>To</span><span>Place</span><span>Why</span><span>Status</span><span />
            </div>
            {stays.length === 0 && (
              <Text size="sm" c="dimmed" py="md">No trips found. Scan the calendar, or add one below.</Text>
            )}
            {stays.map((s) => (
              <div key={s.id} role="listitem" className={`stay${s.status === "detected" ? " needs-review" : ""}`} data-dismissed={s.status === "dismissed" || undefined}>
                <TextInput type="date" size="sm" aria-label="From" defaultValue={s.from} onBlur={(e) => e.currentTarget.value !== s.from && change(s.id, { from: e.currentTarget.value })} />
                <TextInput type="date" size="sm" aria-label="To" defaultValue={s.to} onBlur={(e) => e.currentTarget.value !== s.to && change(s.id, { to: e.currentTarget.value })} />
                <TextInput className="stay-place" size="sm" aria-label="Place" defaultValue={s.place} onBlur={(e) => e.currentTarget.value.trim() && e.currentTarget.value !== s.place && change(s.id, { place: e.currentTarget.value.trim() })} />
                <div className="stay-why" style={{ minWidth: 0 }}>
                  <Text size="xs" c="dimmed" lineClamp={2}>{s.source}</Text>
                  <Text size="xs" c="dimmed" className="tnum">{fmt(s.from)} to {fmt(s.to)}</Text>
                </div>
                <Group gap={8} wrap="nowrap">
                  <span className="dot" data-tone={STATUS_TONE[s.status] || undefined} />
                  <Text size="sm" fw={s.status === "detected" ? 600 : 400}>{STATUS[s.status].label}</Text>
                </Group>
                <Group gap={2} justify="flex-end" wrap="nowrap">
                  {s.status !== "confirmed" && s.status !== "dismissed" && (
                    <Tooltip label="Confirm"><ActionIcon variant="subtle" aria-label={`Confirm ${s.place}`} onClick={() => change(s.id, { status: "confirmed" })}><IconCheck size={17} /></ActionIcon></Tooltip>
                  )}
                  {s.status === "dismissed" ? (
                    <Tooltip label="Count it again"><ActionIcon variant="subtle" color="pencil" aria-label={`Count ${s.place} again`} onClick={() => change(s.id, { status: "confirmed" })}><IconRestore size={17} /></ActionIcon></Tooltip>
                  ) : (
                    <Tooltip label="Ignore this one"><ActionIcon variant="subtle" color="pencil" aria-label={`Ignore ${s.place}`} onClick={() => change(s.id, { status: "dismissed" })}><IconX size={17} /></ActionIcon></Tooltip>
                  )}
                  <Tooltip label="Delete"><ActionIcon variant="subtle" color="pencil" aria-label={`Delete ${s.place}`} onClick={() => change(s.id, { delete: true })}><IconTrash size={17} /></ActionIcon></Tooltip>
                </Group>
              </div>
            ))}
            <div className="stay stay-new" style={{ borderTop: "1px solid var(--rule)", borderRadius: 0, marginTop: 8, paddingTop: 18 }}>
              <TextInput type="date" size="sm" aria-label="New stay from" value={adding.from} onChange={(e) => setAdding({ ...adding, from: e.currentTarget.value })} />
              <TextInput type="date" size="sm" aria-label="New stay to" value={adding.to} onChange={(e) => setAdding({ ...adding, to: e.currentTarget.value })} />
              <TextInput className="stay-place" size="sm" placeholder="City, Region" aria-label="New stay place" value={adding.place} onChange={(e) => setAdding({ ...adding, place: e.currentTarget.value })} />
              <div className="stay-why">
                <Button size="sm" variant="light" leftSection={<IconPlus size={15} />} disabled={!adding.place.trim() || !adding.from}
                        onClick={() => change(null, { place: adding.place.trim(), from: adding.from, to: adding.to || adding.from }).then(() => setAdding({ place: "", from: "", to: "" }))}>
                  Add a stay the calendar missed
                </Button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
