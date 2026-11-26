"use client";

import { useEffect, useId, useState } from "react";
import { AgentName } from "@/components/ui/AgentMark";
import { Chip } from "@/components/ui/Chip";
import { useT } from "@/components/ui/PrefsProvider";
import { currentVersion, timecode, type PlacedShot } from "@/lib/video/timeline";
import type { VideoConnector } from "./types";

const EXTEND_MS = 1500;

/** The shot under the playhead or picked on the timeline: who made it through which connector, the prompt as the
 * DLP policy let it leave, its versions, its caption, and a request to the crew to change it. */
export function ShotPanel({
  shot,
  count,
  connectors,
  flags,
  busy,
  canEdit,
  onUse,
  onCaption,
  onReplace,
  onExtend,
  onRemove,
}: {
  shot: PlacedShot;
  count: number;
  connectors: VideoConnector[];
  flags: { term: string; reason: string | null }[];
  busy: boolean;
  canEdit: boolean;
  onUse: (n: number) => void;
  onCaption: (caption: string) => void;
  onReplace: (instruction: string) => void;
  onExtend: (ms: number) => void;
  onRemove: () => void;
}) {
  const t = useT();
  const uid = useId();
  const v = currentVersion(shot);
  const [caption, setCaption] = useState(shot.caption);
  const [change, setChange] = useState("");
  useEffect(() => {
    setCaption(shot.caption);
    setChange("");
  }, [shot.id, shot.caption]);
  const conn = connectors.find((c) => c.id === v.connector);

  return (
    <section aria-labelledby={`${uid}-h`} className="flex min-h-0 flex-col gap-4 overflow-y-auto border-line bg-panel px-4 py-4 lg:border-l">
      <div>
        <p className="m-0 font-mono text-[11px] font-semibold tracking-wide text-muted">
          {t("video.shot.of", { n: shot.index + 1, count })} {timecode(shot.startMs)} - {timecode(shot.endMs)}
        </p>
        <h2 id={`${uid}-h`} className="m-0 mt-1 text-base font-semibold">
          {shot.title}
        </h2>
      </div>

      <dl className="m-0 grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-2 text-sm">
        <dt className="text-muted">{t("video.shot.madeBy")}</dt>
        <dd className="m-0">
          <AgentName agent={v.agent} />
        </dd>
        <dt className="text-muted">{t("video.shot.connector")}</dt>
        <dd className="m-0 flex flex-wrap items-center gap-2">
          <span>{conn?.label ?? v.connector}</span>
          <Chip tone={v.mode === "live" ? "ok" : "neutral"} mono>
            {v.mode === "live" ? t("video.mode.live") : t("video.mode.sandbox")}
          </Chip>
          {v.media.kind === "job" && (
            <Chip tone="warn" mono>
              {t("video.shot.generating")}
            </Chip>
          )}
          {v.media.kind === "failed" && (
            <span title={v.media.error}>
              <Chip tone="bad" mono>
                {t("video.shot.failed")}
              </Chip>
            </span>
          )}
        </dd>
        {conn && conn.mode !== v.mode && (
          <>
            <dt className="sr-only">{t("video.shot.connector")}</dt>
            <dd className="col-start-2 m-0 text-xs text-muted" title={conn.reason ?? undefined}>
              {t("video.shot.connectorNow", { connector: conn.label, mode: t(`video.mode.${conn.mode}`) })}
              {conn.reason ? `: ${conn.reason}` : ""}
            </dd>
          </>
        )}
        <dt className="text-muted">{t("video.shot.length")}</dt>
        <dd className="m-0 font-mono">{(shot.durationMs / 1000).toFixed(1)} s</dd>
      </dl>

      <div>
        <h3 className="m-0 text-xs font-semibold text-ink-2">{t("video.shot.prompt")}</h3>
        <pre className="m-0 mt-1.5 max-h-40 overflow-auto whitespace-pre-wrap rounded-lg bg-panel-2 p-2.5 font-mono text-xs">{v.prompt}</pre>
        {v.findings.length > 0 && (
          <ul className="m-0 mt-2 flex list-none flex-wrap gap-1.5 p-0" aria-label={t("video.shot.findings")}>
            {v.findings.map((f) => (
              <li key={f.kind}>
                <Chip tone="warn">{t("video.shot.masked", { kind: f.kind, count: f.count })}</Chip>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div>
        <h3 className="m-0 text-xs font-semibold text-ink-2">{t("video.shot.versions")}</h3>
        <ul className="m-0 mt-1.5 flex list-none flex-wrap gap-1.5 p-0">
          {shot.versions.map((x) => (
            <li key={x.n}>
              <button
                type="button"
                disabled={!canEdit || busy || x.n === shot.current}
                aria-pressed={x.n === shot.current}
                onClick={() => onUse(x.n)}
                title={x.note ?? x.op}
                className={`min-h-11 min-w-11 rounded-[10px] border px-2.5 font-mono text-xs font-semibold ${x.n === shot.current ? "border-signal bg-signal-soft text-signal-ink" : "border-line-2 hover:bg-hover"} disabled:cursor-default`}
              >
                <span>v{x.n}</span> <span className="font-normal text-muted">{t(`video.op.${x.op}`)}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          onCaption(caption);
        }}
      >
        <label htmlFor={`${uid}-cap`} className="text-xs font-semibold text-ink-2">
          {t("video.caption.label")}
        </label>
        <textarea
          id={`${uid}-cap`}
          value={caption}
          onChange={(e) => setCaption(e.target.value)}
          readOnly={!canEdit}
          maxLength={500}
          rows={2}
          aria-invalid={flags.length > 0}
          aria-describedby={flags.length ? `${uid}-flag` : undefined}
          className={`mt-1.5 w-full rounded-lg border bg-field p-2 text-sm ${flags.length ? "border-warn" : "border-line-2"}`}
        />
        {flags.length > 0 && (
          <p id={`${uid}-flag`} className="m-0 mt-1 text-xs text-warn">
            {t("video.caption.brand", { terms: flags.map((f) => f.term).join(", ") })}
          </p>
        )}
        {canEdit && (
          <button type="submit" disabled={busy || caption === shot.caption} className="mt-2 min-h-11 rounded-[10px] border border-line-2 px-3 text-sm font-semibold hover:bg-hover disabled:opacity-50">
            {t("video.caption.save")}
          </button>
        )}
      </form>

      {canEdit && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (change.trim()) onReplace(change.trim());
          }}
        >
          <label htmlFor={`${uid}-chg`} className="text-xs font-semibold text-ink-2">
            {t("video.shot.change")}
          </label>
          <textarea
            id={`${uid}-chg`}
            value={change}
            onChange={(e) => setChange(e.target.value)}
            maxLength={2000}
            rows={3}
            placeholder={t("video.shot.changeHint")}
            className="mt-1.5 w-full rounded-lg border border-line-2 bg-field p-2 text-sm"
          />
          <div className="mt-2 flex flex-wrap gap-2">
            <button type="submit" disabled={busy || !change.trim()} className="min-h-11 rounded-[10px] bg-signal px-3 text-sm font-semibold text-on-signal disabled:opacity-50">
              {t("video.shot.regenerate")}
            </button>
            <button type="button" disabled={busy} onClick={() => onExtend(EXTEND_MS)} className="min-h-11 rounded-[10px] border border-line-2 px-3 text-sm font-semibold hover:bg-hover disabled:opacity-50">
              {t("video.shot.extend", { s: EXTEND_MS / 1000 })}
            </button>
            <button type="button" disabled={busy} onClick={onRemove} className="min-h-11 rounded-[10px] px-3 text-sm font-semibold text-bad hover:bg-hover disabled:opacity-50">
              {t("video.shot.remove")}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
