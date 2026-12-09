"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChoiceGroup } from "@/components/ui/ChoiceGroup";
import { useT } from "@/components/ui/PrefsProvider";
import { WaitingCard } from "@/components/ui/WaitingCard";
import { api } from "@/components/create/api";
import { ASPECTS, captions, clampPlayhead, currentVersion, layout, pendingJobs, shotIndexAt, stepShot, timecode, totalMs, type Aspect } from "@/lib/video/timeline";
import { ShotPanel } from "./ShotPanel";
import { VideoChat } from "./VideoChat";
import { VideoTimeline } from "./VideoTimeline";
import type { VideoRender, VideoViewData } from "./types";

type CrewOp =
  | { op: "build" }
  | { op: "voice"; shotIds: string[] | null }
  | { op: "replace"; shotId: string; instruction: string }
  | { op: "extend"; shotId: string; ms: number };

const RATIO: Record<Aspect, string> = { "9:16": "9 / 16", "1:1": "1 / 1", "16:9": "16 / 9" };
const FRAME_W: Record<Aspect, string> = { "9:16": "min(100%, 300px)", "1:1": "min(100%, 420px)", "16:9": "min(100%, 640px)" };
const isAspect = (v: string): v is Aspect => (ASPECTS as readonly string[]).includes(v);
const open = (r: VideoRender) => r.status === "queued" || r.status === "running";

/** The Video screen of one campaign: the crew's chat, the preview in the cut's aspect, the shot panel, and the
 * multi-track timeline with its playhead and pins. Every connector call happens on the server, after DLP. */
export function VideoEditor({ id }: { id: string }) {
  const t = useT();
  const [view, setView] = useState<VideoViewData | null>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [playhead, setPlayhead] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [epoch, setEpoch] = useState(0);
  const [picked, setPicked] = useState<string | null>(null);
  const [pinText, setPinText] = useState("");
  const [download, setDownload] = useState<{ assetId: string; url: string } | null>(null);
  const video = useRef<HTMLVideoElement>(null);
  const head = useRef(0);
  head.current = playhead;

  const load = useCallback(async () => {
    try {
      setView(await api<VideoViewData>(`/api/campaigns/${id}/video`));
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, [id]);
  useEffect(() => {
    void load();
  }, [load]);

  // Poll while an export is open (the callback updates the row on the server), or while a shot or a voice-over line
  // waits on a provider's job (the cut takes the job's asset when it settles).
  const exporting = view?.renders.some(open) ?? false;
  const generating = view ? pendingJobs(view.cut.timeline).length > 0 : false;
  useEffect(() => {
    if (!exporting && !generating) return;
    const timer = setTimeout(() => void load(), exporting ? 2500 : 5000);
    return () => clearTimeout(timer);
  }, [exporting, generating, view, load]);

  const timeline = view?.cut.timeline;
  const end = timeline ? totalMs(timeline) : 0;
  const aspect: Aspect = view && isAspect(view.cut.aspect) ? view.cut.aspect : "9:16";
  const shots = useMemo(() => (timeline ? layout(timeline) : []), [timeline]);
  const atIndex = timeline ? shotIndexAt(timeline, playhead) : -1;
  const selected = shots.find((s) => s.id === picked) ?? shots[atIndex] ?? null;
  const playingShot = shots[atIndex] ?? null;
  const caption = timeline ? captions(timeline).find((c) => playhead >= c.startMs && playhead < c.endMs) : undefined;
  const flagged = useMemo(() => new Set(Object.keys(view?.flags ?? {})), [view?.flags]);

  // Playback: the playhead runs on the frame clock and stops at the end.
  useEffect(() => {
    if (!playing || !end) return;
    const startAt = performance.now();
    const from = head.current;
    let frame = requestAnimationFrame(function tick(now) {
      const next = from + (now - startAt);
      if (next >= end) {
        setPlayhead(end - 1);
        setPlaying(false);
        return;
      }
      setPlayhead(next);
      frame = requestAnimationFrame(tick);
    });
    return () => cancelAnimationFrame(frame);
    // a seek restarts the clock from the new place
  }, [playing, end, epoch]);

  const seek = useCallback(
    (ms: number) => {
      if (!timeline) return;
      setPlayhead(clampPlayhead(timeline, ms));
      setEpoch((n) => n + 1);
    },
    [timeline],
  );
  const step = useCallback(
    (dir: -1 | 1) => {
      if (!timeline) return;
      setPicked(null);
      setPlayhead(stepShot(timeline, playhead, dir));
      setEpoch((n) => n + 1);
    },
    [timeline, playhead],
  );

  // A clip of a live connector plays in sync with the playhead: its https address, or its asset's link from the bucket.
  const playingMedia = playingShot ? currentVersion(playingShot).media : null;
  const playingAsset = playingMedia?.kind === "asset" ? playingMedia.assetId : null;
  const [assetUrls, setAssetUrls] = useState<Record<string, string>>({});
  useEffect(() => {
    if (!playingAsset || assetUrls[playingAsset]) return;
    api<{ url: string }>(`/api/dam/assets/${playingAsset}/url`)
      .then((r) => setAssetUrls((m) => ({ ...m, [playingAsset]: r.url })))
      .catch(() => undefined);
  }, [playingAsset, assetUrls]);
  const clipUrl = playingMedia?.kind === "url" ? playingMedia.url : playingAsset ? (assetUrls[playingAsset] ?? null) : null;
  useEffect(() => {
    const el = video.current;
    if (!el || !playingShot) return;
    const want = (playhead - playingShot.startMs) / 1000;
    if (Math.abs(el.currentTime - want) > 0.3) el.currentTime = Math.max(0, want);
    if (playing && el.paused) void el.play().catch(() => undefined);
    if (!playing && !el.paused) el.pause();
  }, [playhead, playing, playingShot, clipUrl]);

  // The latest finished export, as a link straight from the bucket.
  const done = view?.renders.find((r) => r.status === "done");
  useEffect(() => {
    if (!done || download?.assetId === done.assetId) return;
    api<{ url: string }>(`/api/dam/assets/${done.assetId}/url`)
      .then((r) => setDownload({ assetId: done.assetId, url: r.url }))
      .catch(() => undefined);
  }, [done, download?.assetId]);

  if (!view || !timeline) {
    return (
      <p className="p-6 text-muted" role="status">
        {error || t("video.loading")}
      </p>
    );
  }
  const canAsk = view.canEdit && view.campaign.hubProject;
  const latest = view.renders[0];

  async function run(label: string, fn: () => Promise<unknown>) {
    setBusy(true);
    setStatus(label);
    try {
      await fn();
      setStatus("");
    } catch (e) {
      setStatus((e as Error).message);
    } finally {
      setBusy(false);
      await load();
    }
  }
  const ask = (request: CrewOp | null, text?: string) =>
    run(t("video.status.working"), async () => {
      const r = await api<{ shotId: string | null; blocked: number }>(`/api/campaigns/${id}/video/chat`, {
        method: "POST",
        body: { playheadMs: Math.round(playhead), ...(request ? { request } : {}), ...(text ? { text } : {}) },
      });
      if (r.shotId) setPicked(r.shotId);
    });
  const edit = (body: Record<string, unknown>) => run(t("video.status.saving"), () => api(`/api/campaigns/${id}/video`, { method: "PATCH", body }));

  function onKey(e: React.KeyboardEvent) {
    const tag = (e.target as HTMLElement).tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (e.target as HTMLElement).isContentEditable) return;
    if (e.key === " " || e.key === "k") {
      e.preventDefault();
      setPlaying((p) => !p);
    } else if (e.key === "j") step(-1);
    else if (e.key === "l") step(1);
  }

  const exportLabel = latest && open(latest) ? t("video.export.progress", { progress: latest.progress }) : t("video.export.mp4");

  return (
    <div className="flex min-h-[calc(100vh-56px)] flex-col" onKeyDown={onKey}>
      <div className="flex flex-wrap items-center gap-3 border-b border-line bg-panel px-4 py-2.5">
        <div className="min-w-0 flex-1">
          <p className="m-0 text-xs text-muted">{t("video.title")}</p>
          <h1 className="m-0 truncate text-lg font-semibold">{view.campaign.title}</h1>
        </div>
        <ChoiceGroup
          label={t("video.aspect")}
          value={aspect}
          options={ASPECTS.map((a) => ({ value: a, label: a, ariaLabel: t("video.aspectOf", { aspect: a }) }))}
          onChange={(a) => (view.canEdit ? void edit({ op: "aspect", aspect: a }) : undefined)}
          size="sm"
        />
        <span role="status" aria-live="polite" className="min-w-0 max-w-[320px] truncate rounded-full bg-panel-2 px-3 py-1 text-xs text-ink-2">
          {status || (latest ? t(`video.render.${latest.status}`, { progress: latest.progress }) : t("video.status.idle", { revision: view.cut.revision }))}
        </span>
        {download && (
          <a href={download.url} className="inline-flex min-h-11 items-center rounded-[10px] border border-line-2 px-3 text-sm font-semibold hover:bg-hover">
            {t("video.export.download")}
          </a>
        )}
        {view.canEdit && done && done.revision === view.cut.revision && (
          <button
            type="button"
            disabled={busy}
            onClick={() => void run(t("video.status.saving"), () => api(`/api/campaigns/${id}/video/review`, { method: "POST", body: { renderId: done.id } }))}
            title={t("video.review.hint")}
            className="min-h-11 rounded-[10px] border border-line-2 px-3 text-sm font-semibold hover:bg-hover disabled:opacity-50"
          >
            {t("video.review.send")}
          </button>
        )}
        {view.canEdit && (
          <button
            type="button"
            disabled={busy || !view.renderReady || !shots.length || Boolean(latest && open(latest))}
            onClick={() => void run(t("video.status.exporting"), () => api(`/api/campaigns/${id}/video/renders`, { method: "POST", body: { aspect } }))}
            title={view.renderReady ? undefined : t("video.export.unavailable")}
            className="min-h-11 rounded-[10px] bg-signal px-3.5 text-sm font-semibold text-on-signal disabled:opacity-50"
          >
            {exportLabel}
          </button>
        )}
      </div>

      {!view.campaign.hubProject && (
        <div className="px-4 pt-3">
          <WaitingCard title={t("video.noHub.title")}>{t("video.noHub.body")}</WaitingCard>
        </div>
      )}
      {latest?.status === "failed" && latest.error && (
        <p role="alert" className="m-0 mx-4 mt-3 rounded-lg bg-bad-soft px-3 py-2 text-sm text-bad">
          {t("video.render.failedBecause", { error: latest.error })}
        </p>
      )}

      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[340px_1fr_340px]">
        <VideoChat
          items={view.chat}
          busy={busy}
          canAsk={canAsk}
          onSend={(text) => ask(null, text)}
          onBuild={() => void ask({ op: "build" })}
          onVoice={() => void ask({ op: "voice", shotIds: null })}
          note={t("video.chat.note", { time: timecode(playhead) })}
        />

        <section aria-label={t("video.preview")} className="flex min-w-0 flex-col items-center gap-3 bg-stage px-4 py-5">
          <div className="relative overflow-hidden rounded-lg shadow-lg" style={{ aspectRatio: RATIO[aspect], width: FRAME_W[aspect], background: playingShot?.tone ?? "var(--color-panel-2)" }}>
            {clipUrl ? (
              <video ref={video} key={clipUrl} src={clipUrl} muted playsInline preload="auto" className="absolute inset-0 h-full w-full object-cover" aria-label={playingShot?.title} />
            ) : playingShot ? (
              <div className="absolute inset-0 flex flex-col items-center justify-center gap-1 p-4 text-center text-white">
                <span className={`font-mono text-[11px] opacity-70 ${playingMedia?.kind === "job" ? "motion-safe:animate-pulse" : ""}`} role={playingMedia?.kind === "job" ? "status" : undefined}>
                  {playingMedia?.kind === "job"
                    ? t("video.preview.generating", { connector: currentVersion(playingShot).connector })
                    : playingMedia?.kind === "failed"
                      ? t("video.preview.failed", { connector: currentVersion(playingShot).connector, error: playingMedia.error })
                      : t("video.preview.standIn", { connector: currentVersion(playingShot).connector })}
                </span>
                <span className="text-sm font-semibold">{playingShot.title}</span>
              </div>
            ) : (
              <div className="absolute inset-0 flex items-center justify-center p-4 text-center text-sm text-muted">{t("video.preview.empty")}</div>
            )}
            <div aria-hidden="true" className="pointer-events-none absolute inset-[6%] rounded border border-dashed border-white/40" />
            {caption && (
              <p className="absolute inset-x-[8%] bottom-[12%] m-0 rounded bg-black/60 px-2 py-1 text-center text-sm font-semibold text-white" aria-live="off">
                {caption.text}
              </p>
            )}
          </div>
          <div className="flex items-center gap-2" role="group" aria-label={t("video.transport")}>
            <button type="button" onClick={() => step(-1)} disabled={!end} aria-label={t("video.prevShot")} className="flex h-11 w-11 items-center justify-center rounded-full border border-line-2 bg-panel hover:bg-hover disabled:opacity-50">
              <svg aria-hidden="true" viewBox="0 0 16 16" className="h-4 w-4" fill="currentColor">
                <path d="M3 3h2v10H3zM13 3v10L6 8z" />
              </svg>
            </button>
            <button
              type="button"
              onClick={() => {
                if (!playing && playhead >= end - 1) setPlayhead(0);
                setPlaying((p) => !p);
              }}
              disabled={!end}
              aria-label={playing ? t("video.pause") : t("video.play")}
              aria-pressed={playing}
              className="flex h-11 w-11 items-center justify-center rounded-full bg-signal text-on-signal disabled:opacity-50"
            >
              <svg aria-hidden="true" viewBox="0 0 16 16" className="h-4 w-4" fill="currentColor">
                {playing ? <path d="M4 3h3v10H4zM9 3h3v10H9z" /> : <path d="M4 2.5v11L13 8z" />}
              </svg>
            </button>
            <button type="button" onClick={() => step(1)} disabled={!end} aria-label={t("video.nextShot")} className="flex h-11 w-11 items-center justify-center rounded-full border border-line-2 bg-panel hover:bg-hover disabled:opacity-50">
              <svg aria-hidden="true" viewBox="0 0 16 16" className="h-4 w-4" fill="currentColor">
                <path d="M11 3h2v10h-2zM3 3v10l7-5z" />
              </svg>
            </button>
            <span className="ml-2 font-mono text-sm text-ink-2" aria-label={t("video.timecode")}>
              {timecode(playhead)} / {timecode(end)}
            </span>
          </div>
          <p className="m-0 text-xs text-muted">{t("video.keys")}</p>
        </section>

        {selected ? (
          <ShotPanel
            shot={selected}
            count={shots.length}
            connectors={view.connectors}
            flags={view.flags[selected.id] ?? []}
            busy={busy}
            canEdit={view.canEdit}
            onUse={(n) => void edit({ op: "use", shotId: selected.id, n })}
            onCaption={(c) => void edit({ op: "caption", shotId: selected.id, caption: c })}
            onReplace={(instruction) => (canAsk ? void ask({ op: "replace", shotId: selected.id, instruction }) : undefined)}
            onExtend={(ms) => (canAsk ? void ask({ op: "extend", shotId: selected.id, ms }) : undefined)}
            onRemove={() => {
              setPicked(null);
              void edit({ op: "remove", shotId: selected.id });
            }}
          />
        ) : (
          <section className="border-line bg-panel px-4 py-4 text-sm text-muted lg:border-l">{t("video.shot.none")}</section>
        )}
      </div>

      <section aria-label={t("video.timeline")} className="space-y-3 border-t border-line bg-panel px-4 py-3">
        <VideoTimeline
          timeline={timeline}
          playheadMs={playhead}
          selected={selected?.id ?? null}
          flagged={flagged}
          pins={view.pins}
          onSeek={(ms) => {
            setPicked(null);
            seek(ms);
          }}
          onSelect={(shotId, startMs) => {
            setPicked(shotId);
            seek(startMs);
          }}
        />
        <div className="grid gap-3 lg:grid-cols-[1fr_1fr]">
          {view.canEdit && (
            <form
              className="flex flex-wrap items-end gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                const body = pinText.trim();
                if (!body) return;
                void run(t("video.status.saving"), async () => {
                  await api(`/api/campaigns/${id}/video/pins`, { method: "POST", body: { timeMs: Math.round(playhead), body } });
                  setPinText("");
                });
              }}
            >
              <label className="flex min-w-[220px] flex-1 flex-col text-xs font-semibold text-ink-2">
                {t("video.pin.label", { time: timecode(playhead) })}
                <input value={pinText} onChange={(e) => setPinText(e.target.value)} maxLength={2000} className="mt-1 min-h-11 rounded-lg border border-line-2 bg-field px-2.5 text-sm font-normal" />
              </label>
              <button type="submit" disabled={busy || !pinText.trim()} className="min-h-11 rounded-[10px] border border-line-2 px-3 text-sm font-semibold hover:bg-hover disabled:opacity-50">
                {t("video.pin.add")}
              </button>
            </form>
          )}
          <div>
            <h2 className="m-0 text-xs font-semibold text-ink-2">{t("video.pin.notes", { count: view.pins.filter((p) => !p.resolved).length })}</h2>
            {view.pins.length === 0 ? (
              <p className="m-0 mt-1 text-sm text-muted">{t("video.pin.none")}</p>
            ) : (
              <ul className="m-0 mt-1 max-h-40 list-none space-y-1 overflow-y-auto p-0">
                {view.pins.map((p) => (
                  <li key={p.id} className="flex items-center gap-2 text-sm">
                    <button type="button" onClick={() => seek(p.timeMs)} className="min-h-11 shrink-0 rounded-lg px-2 font-mono text-xs text-signal-ink hover:bg-hover" aria-label={t("video.pin.goto", { time: timecode(p.timeMs), body: p.body })}>
                      {timecode(p.timeMs)}
                    </button>
                    <span className={`min-w-0 flex-1 ${p.resolved ? "text-muted line-through" : ""}`}>{p.body}</span>
                    {view.canEdit && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void run(t("video.status.saving"), () => api(`/api/campaigns/${id}/video/pins`, { method: "PATCH", body: { pinId: p.id, resolved: !p.resolved } }))}
                        className="min-h-11 shrink-0 rounded-lg px-2 text-xs font-semibold hover:bg-hover"
                      >
                        {p.resolved ? t("video.pin.reopen") : t("video.pin.resolve")}
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
