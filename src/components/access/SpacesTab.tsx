"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/components/create/api";
import { Button } from "@/components/ui/Button";
import { Chip } from "@/components/ui/Chip";
import { useT } from "@/components/ui/PrefsProvider";
import type { SpaceHubView } from "@/lib/spaces/hub-project";
import { field } from "./shared";

// The Spaces tab: bind a brand space to a hub project, then write its crew profiles there with one button.

function Row({ space, reload }: { space: SpaceHubView; reload: () => Promise<void> }) {
  const t = useT();
  const [project, setProject] = useState(space.hubProject ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  async function run(what: () => Promise<string>) {
    setBusy(true);
    setError("");
    setNote("");
    try {
      setNote(await what());
      await reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const save = () =>
    run(async () => {
      await api(`/api/access/spaces/${encodeURIComponent(space.slug)}/hub-project`, { method: "PUT", body: { project } });
      return t("acc.spaces.saved");
    });
  const sync = () =>
    run(async () => {
      const r = await api<{ synced: { handle: string; action: string }[] }>(`/api/access/spaces/${encodeURIComponent(space.slug)}/crew-sync`, { method: "POST", body: {} });
      return t("acc.spaces.synced", { changed: r.synced.filter((s) => s.action !== "unchanged").length, total: r.synced.length });
    });
  return (
    <li className="flex flex-col gap-2 border-b border-line px-4 py-3 last:border-b-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold">{space.name}</span>
        <Chip mono>{space.slug}</Chip>
        {!space.hubProject && <Chip tone="warn">{t("acc.spaces.unbound")}</Chip>}
      </div>
      <div className="flex flex-wrap items-end gap-2">
        <label className="flex min-w-0 flex-[1_1_240px] flex-col gap-1 text-sm text-ink-2">
          {t("acc.spaces.project")}
          <input value={project} onChange={(e) => setProject(e.target.value)} maxLength={100} autoComplete="off" spellCheck={false} className={`${field} font-mono`} />
        </label>
        <Button variant="primary" className="min-h-11" disabled={busy || project.trim() === (space.hubProject ?? "")} onClick={() => void save()}>
          {t("acc.spaces.save")}
        </Button>
        <Button variant="ghost" className="min-h-11" disabled={busy || !space.hubProject} onClick={() => void sync()}>
          {t("acc.spaces.sync")}
        </Button>
      </div>
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
      {note && (
        <p role="status" className="m-0 text-sm text-ink-2">
          {note}
        </p>
      )}
    </li>
  );
}

export function SpacesTab() {
  const t = useT();
  const [spaces, setSpaces] = useState<SpaceHubView[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      setSpaces((await api<{ spaces: SpaceHubView[] }>("/api/access/spaces")).spaces);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  return (
    <div className="flex flex-col gap-3">
      <p className="m-0 max-w-[760px] text-[13px] leading-normal text-ink-2">{t("acc.spaces.note")}</p>
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
      {spaces ? (
        <ul aria-label={t("acc.tab.spaces")} className="m-0 list-none overflow-hidden rounded-[14px] border border-line bg-panel p-0">
          {spaces.map((s) => (
            <Row key={`${s.slug}:${s.hubProject ?? ""}`} space={s} reload={load} />
          ))}
        </ul>
      ) : (
        !error && <p className="m-0 text-ink-2">{t("acc.loading")}</p>
      )}
    </div>
  );
}
