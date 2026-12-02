"use client";

import { useEffect, useId, useState } from "react";
import { api } from "@/components/create/api";
import { useT } from "@/components/ui/PrefsProvider";
import { captions, currentVersion, layout, musicEnvelope, pinPercent, placedVoice, timecode, totalMs, type Media, type Timeline } from "@/lib/video/timeline";
import { audioUrlOf, barHeights, browserDecode, decodePeaks } from "@/lib/video/waveform";
import type { VideoPin } from "./types";

const pct = (ms: number, end: number) => (end ? (ms / end) * 100 : 0);

const BARS = 24;
/** Decoded peaks by media, kept for the page's life: a line's audio is fetched and decoded once. */
const decoded = new Map<string, Promise<number[] | null>>();
const mediaKey = (m: Media) => (m.kind === "url" ? m.url : m.kind === "asset" ? m.assetId : null);

function peaksOf(media: Media): Promise<number[] | null> {
  const key = mediaKey(media);
  if (!key) return Promise.resolve(null);
  let p = decoded.get(key);
  if (!p) {
    p = audioUrlOf(media, (id) => api<{ url: string }>(`/api/dam/assets/${id}/url`).then((r) => r.url, () => null)).then((url) =>
      url ? decodePeaks(url, BARS, { fetch: (u) => fetch(u as string), decode: browserDecode }) : null,
    );
    decoded.set(key, p);
  }
  return p;
}

/** A voice line's waveform from its decoded audio; a line with no audio yet draws a flat line, never made-up bars. */
function VoiceWave({ media }: { media: Media }) {
  const key = mediaKey(media);
  const [shown, setShown] = useState<{ key: string; bars: number[] | null } | null>(null);
  useEffect(() => {
    if (!key) return;
    let live = true;
    void peaksOf(media).then((p) => {
      if (live) setShown({ key, bars: p });
    });
    return () => {
      live = false;
    };
  }, [key, media]);
  const bars = shown && shown.key === key ? shown.bars : null;
  if (!bars) return <span aria-hidden="true" className="h-px flex-1 bg-signal/60" />;
  return (
    <>
      {barHeights(bars).map((b, i) => (
        <span key={i} aria-hidden="true" className="w-[2px] shrink-0 rounded-sm bg-signal" style={{ height: `${b}%` }} />
      ))}
    </>
  );
}

function Track({ label, children, id }: { label: string; children: React.ReactNode; id: string }) {
  return (
    <div role="group" aria-labelledby={id} className="grid grid-cols-[84px_1fr] items-stretch gap-2">
      <span id={id} className="self-center font-mono text-[11px] font-semibold tracking-wide text-muted">
        {label}
      </span>
      <div className="relative min-h-11 rounded-lg bg-panel-2">{children}</div>
    </div>
  );
}

/** The cut's tracks under the preview: shots, captions, voice-over, the music bed with its ducking drawn as an
 * envelope, the pins on the ruler and the playhead (a slider, so the keyboard moves it too). */
export function VideoTimeline({
  timeline,
  playheadMs,
  selected,
  flagged,
  pins,
  onSeek,
  onSelect,
}: {
  timeline: Timeline;
  playheadMs: number;
  selected: string | null;
  flagged: Set<string>;
  pins: VideoPin[];
  onSeek: (ms: number) => void;
  onSelect: (shotId: string, startMs: number) => void;
}) {
  const t = useT();
  const uid = useId();
  const end = totalMs(timeline);
  const shots = layout(timeline);
  const caps = captions(timeline);
  const voice = placedVoice(timeline);
  const env = musicEnvelope(timeline, 160);
  const seconds = Math.ceil(end / 1000);
  const step = seconds > 60 ? 10 : seconds > 20 ? 5 : 1;
  const ticks = Array.from({ length: Math.floor(seconds / step) + 1 }, (_, i) => i * step * 1000).filter((ms) => ms <= end);
  const lo = timeline.music.gainDb + timeline.music.duckDb;
  const hi = timeline.music.gainDb;
  const envY = (db: number) => (hi === lo ? 12 : 4 + ((hi - db) / (hi - lo)) * 30);
  const open = pins.filter((p) => !p.resolved);

  if (!end) return <p className="m-0 rounded-lg border border-dashed border-line-2 p-4 text-sm text-muted">{t("video.timeline.empty")}</p>;

  return (
    <div className="space-y-1.5">
      <div className="grid grid-cols-[84px_1fr] gap-2">
        <span />
        <div className="relative h-6" aria-hidden="true">
          {ticks.map((ms) => (
            <span key={ms} className="absolute top-0 -translate-x-1/2 font-mono text-[10px] text-muted" style={{ left: `${pct(ms, end)}%` }}>
              {ms / 1000}s
            </span>
          ))}
        </div>
      </div>
      {open.length > 0 && (
        <div className="grid grid-cols-[84px_1fr] gap-2">
          <span className="self-center font-mono text-[11px] font-semibold tracking-wide text-muted">{t("video.track.pins")}</span>
          <div className="relative h-11">
            {open.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => onSeek(p.timeMs)}
                aria-label={t("video.pin.goto", { time: timecode(p.timeMs), body: p.body })}
                title={p.body}
                className="absolute top-0 flex h-11 w-11 -translate-x-1/2 items-center justify-center rounded-full hover:bg-hover"
                style={{ left: `${pinPercent(timeline, p.timeMs)}%` }}
              >
                <span aria-hidden="true" className="block h-3 w-3 rotate-45 rounded-[2px] bg-warn" />
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="relative space-y-1.5">
        <Track label={t("video.track.video")} id={`${uid}-v`}>
          {shots.map((s) => (
            <button
              key={s.id}
              type="button"
              onClick={() => onSelect(s.id, s.startMs)}
              aria-pressed={selected === s.id}
              aria-label={`${t("video.shot.select", { n: s.index + 1, title: s.title, time: timecode(s.startMs) })}${currentVersion(s).media.kind === "job" ? `, ${t("video.shot.generating")}` : currentVersion(s).media.kind === "failed" ? `, ${t("video.shot.failed")}` : ""}`}
              className={`absolute inset-y-1 overflow-hidden rounded-md border px-1.5 text-left text-[11px] font-semibold text-white ${selected === s.id ? "border-signal ring-2 ring-signal" : "border-transparent"} ${currentVersion(s).media.kind === "job" ? "motion-safe:animate-pulse" : ""} ${currentVersion(s).media.kind === "failed" ? "outline outline-1 outline-dashed outline-bad" : ""}`}
              style={{ left: `calc(${pct(s.startMs, end)}% + 1px)`, width: `calc(${pct(s.durationMs, end)}% - 2px)`, background: s.tone }}
            >
              <span className="block truncate">
                {s.index + 1}. {s.title}
              </span>
            </button>
          ))}
        </Track>
        <Track label={t("video.track.captions")} id={`${uid}-c`}>
          {caps.map((c) => (
            <span
              key={c.shotId}
              className={`absolute inset-y-1.5 truncate rounded-md border bg-surface px-1.5 text-[11px] leading-7 ${flagged.has(c.shotId) ? "border-warn text-warn" : "border-line-2 text-ink-2"}`}
              style={{ left: `calc(${pct(c.startMs, end)}% + 1px)`, width: `calc(${pct(c.endMs - c.startMs, end)}% - 2px)` }}
              title={c.text}
            >
              {flagged.has(c.shotId) && <span className="sr-only">{t("video.caption.flagged")}: </span>}
              {c.text}
            </span>
          ))}
        </Track>
        <Track label={t("video.track.voice")} id={`${uid}-o`}>
          {voice.length === 0 && <span className="absolute inset-0 flex items-center px-2 text-[11px] text-muted">{t("video.track.noVoice")}</span>}
          {voice.map((v) => (
            <span
              key={v.id}
              className="absolute inset-y-1.5 flex items-center gap-[2px] overflow-hidden rounded-md bg-signal-soft px-1"
              style={{ left: `${pct(v.startMs, end)}%`, width: `${pct(v.endMs - v.startMs, end)}%` }}
              title={v.text}
            >
              <span className="sr-only">
                {timecode(v.startMs)}: {v.text}
              </span>
              <VoiceWave media={v.media} />
            </span>
          ))}
        </Track>
        <Track label={t("video.track.music")} id={`${uid}-m`}>
          <svg viewBox="0 0 1000 40" preserveAspectRatio="none" className="absolute inset-0 h-full w-full" role="img" aria-label={t("video.music.envelope", { name: timeline.music.name, duck: timeline.music.duckDb })}>
            <polyline
              fill="none"
              stroke="var(--color-ok)"
              strokeWidth="2"
              vectorEffect="non-scaling-stroke"
              points={env.map((p) => `${(pct(p.ms, end) * 10).toFixed(1)},${envY(p.db).toFixed(1)}`).join(" ")}
            />
          </svg>
          <span className="absolute bottom-0.5 left-1.5 text-[10px] text-muted">{timeline.music.name}</span>
        </Track>

        <div aria-hidden="true" className="pointer-events-none absolute inset-y-0 left-[92px] right-0">
          <span className="absolute inset-y-0 w-0.5 -translate-x-1/2 bg-signal" style={{ left: `${pct(playheadMs, end)}%` }} />
        </div>
      </div>

      <div className="grid grid-cols-[84px_1fr] items-center gap-2">
        <label htmlFor={`${uid}-ph`} className="font-mono text-[11px] font-semibold tracking-wide text-muted">
          {t("video.playhead")}
        </label>
        <input
          id={`${uid}-ph`}
          type="range"
          min={0}
          max={Math.max(0, end - 1)}
          step={100}
          value={Math.min(playheadMs, Math.max(0, end - 1))}
          onChange={(e) => onSeek(Number(e.target.value))}
          aria-valuetext={timecode(playheadMs)}
          className="h-11 w-full accent-[var(--color-signal)]"
        />
      </div>
    </div>
  );
}
