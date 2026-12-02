import { useCallback, useEffect, useState } from "react";
import { Button, Code, Group, Loader, Modal, Stack, Text, Title } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconDatabase, IconDownload, IconRestore } from "@tabler/icons-react";
import { api, download, type Backup } from "../api";
import { bytes, OpsTabs, when } from "../ui/ops";

const KIND: Record<Backup["kind"], string> = {
  daily: "Daily",
  weekly: "Weekly",
  "pre-restore": "Taken before a restore",
  other: "Snapshot",
};

type BackupList = { folder: string; backups: Backup[]; keep: { daily: number; weekly: number } };

export default function BackupsView({ onRestored }: { onRestored: () => void }) {
  const [data, setData] = useState<BackupList | null>(null);
  const [busy, setBusy] = useState<"" | "backup" | "export" | "restore">("");
  const [confirming, setConfirming] = useState<Backup | null>(null);

  const load = useCallback(async () => setData(await api<BackupList>("/backups")), []);
  useEffect(() => {
    load().catch(() => {});
  }, [load]);

  async function backupNow() {
    setBusy("backup");
    try {
      const r = await api<{ ok: boolean; message?: string; error?: string }>("/backups", { method: "POST", body: { trigger: "ui" } });
      notifications.show({ color: r.ok ? undefined : "proof", title: r.ok ? "Backed up" : "Backup failed", message: r.message || r.error || "" });
      await load();
    } catch (e) {
      notifications.show({ color: "proof", title: "Backup failed", message: String(e) });
    } finally {
      setBusy("");
    }
  }

  async function restore(b: Backup) {
    setBusy("restore");
    try {
      const r = await api<{ restored: string; safety_backup: string }>("/backups/restore", { method: "POST", body: { name: b.name, trigger: "ui" } });
      notifications.show({ title: "Restored", message: `The paper is back to ${b.name}. What was there before is saved as ${r.safety_backup}.` });
      setConfirming(null);
      await load();
      onRestored();
    } catch (e) {
      notifications.show({ color: "proof", title: "Not restored", message: String(e).replace(/^Error: /, "") });
    } finally {
      setBusy("");
    }
  }

  async function exportFiles() {
    setBusy("export");
    try {
      const name = await download("/export");
      notifications.show({ title: "Export ready", message: `Saved ${name}.` });
    } catch (e) {
      notifications.show({ color: "proof", title: "Export failed", message: String(e) });
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="page" style={{ maxWidth: 960 }}>
      <div className="page-head">
        <Title order={1}>Operations</Title>
        <OpsTabs current="backups" />
        <Text c="dimmed" mt="md" className="measure">
          Everything the paper knows lives in one database. Snapshots of it are taken every night; you can take one now or go back to any of them.
        </Text>
      </div>

      <div className="leaf">
        <section className="group">
          <div>
            <h2 className="group-title">Snapshots</h2>
            <p className="group-note">
              {data ? `The last ${data.keep.daily} days and ${data.keep.weekly} weeks are kept.` : ""} Restoring one replaces sections, settings, editions and history.
            </p>
          </div>
          <Stack gap="md">
            <Group>
              <Button variant="default" leftSection={busy === "backup" ? <Loader size={14} /> : <IconDatabase size={16} />} disabled={!!busy} onClick={backupNow}>
                {busy === "backup" ? "Backing up" : "Back up now"}
              </Button>
            </Group>
            {!data ? <Loader /> : data.backups.length === 0 ? (
              <Text size="sm" c="dimmed">No snapshots yet.</Text>
            ) : (
              <div className="rows">
                {data.backups.map((b) => (
                  <div key={b.name} className="row">
                    <div style={{ minWidth: 0 }}>
                      <Text fw={500} className="tnum">
                        {new Date(b.date + "T12:00").toLocaleDateString([], { weekday: "short", month: "short", day: "numeric", year: "numeric" })}
                      </Text>
                      <Text className="row-meta">{KIND[b.kind]}, {bytes(b.size)}, saved {when(b.modified)}</Text>
                    </div>
                    <Button size="compact-sm" variant="subtle" color="pencil" leftSection={<IconRestore size={14} />} disabled={!!busy}
                            onClick={() => setConfirming(b)}>Restore</Button>
                  </div>
                ))}
              </div>
            )}
            {data && <Text size="xs" c="dimmed">Kept in <Code>{data.folder}</Code></Text>}
          </Stack>
        </section>

        <section className="group">
          <div>
            <h2 className="group-title">Plain files</h2>
            <p className="group-note">A zip of the settings, sections, editions and history as readable files, for safekeeping or another server.</p>
          </div>
          <Stack gap="sm" align="flex-start">
            <Button variant="default" leftSection={busy === "export" ? <Loader size={14} /> : <IconDownload size={16} />} disabled={!!busy} onClick={exportFiles}>
              {busy === "export" ? "Preparing" : "Download export"}
            </Button>
            <Text size="xs" c="dimmed">Load it again with <Code>kindle-update import-files DIR</Code>.</Text>
          </Stack>
        </section>
      </div>

      <Modal opened={!!confirming} onClose={() => setConfirming(null)} title={<Title order={3}>Restore this snapshot?</Title>}>
        {confirming && (
          <Stack>
            <Text size="sm">
              The paper goes back to how it was on {new Date(confirming.date + "T12:00").toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" })}:
              sections, settings, editions and history.
            </Text>
            <Text size="sm" c="dimmed">
              Before anything changes, a snapshot of the paper as it is now is taken, so you can undo this by restoring that one.
            </Text>
            <Group justify="flex-end">
              <Button variant="subtle" color="pencil" onClick={() => setConfirming(null)}>Cancel</Button>
              <Button color="proof" loading={busy === "restore"} onClick={() => restore(confirming)}>Restore</Button>
            </Group>
          </Stack>
        )}
      </Modal>
    </div>
  );
}
