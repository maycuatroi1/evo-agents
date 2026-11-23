"use client";

import { useRef, useState } from "react";
import { FORMATS, type FormatKey } from "@/lib/create/flow";
import { BP, SAFE_MARGIN, headOf, outsideSafeArea, pinAt, timecode, undoTarget } from "@/lib/create/proofing";
import { SegmentedControl } from "../SegmentedControl";
import { api } from "./api";
import type { PinRow, VersionRow } from "./types";

interface Props {
  campaign: string;
  formats: readonly FormatKey[];
  versions: VersionRow[];
  pins: PinRow[];
  onChange: () => void;
}

/** The artboard: one deliverable per format, its head version, a 15% legal safe grid, review pins and undo. */
export function Artboard({ campaign, formats, versions, pins, onChange }: Props) {
  const [format, setFormat] = useState<FormatKey>(formats[0] ?? "kv");
  const [grid, setGrid] = useState(true);
  const [draft, setDraft] = useState("");
  const [pinDraft, setPinDraft] = useState<{ x: number; y: number } | null>(null);
  const [pinBody, setPinBody] = useState("");
  const [seconds, setSeconds] = useState("0");
  const [error, setError] = useState("");
  const board = useRef<HTMLDivElement>(null);

  const spec = FORMATS.find((f) => f.key === format)!;
  const mine = versions.filter((v) => v.format === format);
  const head = headOf(mine);
  const headPins = pins.filter((p) => p.versionId === head?.id);
  const options = FORMATS.filter((f) => formats.includes(f.key)).map((f) => ({ value: f.key, label: f.label }));

  async function act(fn: () => Promise<unknown>) {
    setError("");
    try {
      await fn();
      onChange();
    } catch (e) {
      setError((e as Error).message);
    }
  }
  const addVersion = () =>
    act(async () => {
      await api(`/api/campaigns/${campaign}/versions`, { method: "POST", body: { format, body: draft } });
      setDraft("");
    });
  const undo = () => act(() => api(`/api/campaigns/${campaign}/versions/undo`, { method: "POST", body: { format } }));
  const addPin = () =>
    act(async () => {
      if (!head) return;
      const pin =
        format === "storyboard"
          ? { kind: "timecode", timeMs: Math.round(Number(seconds) * 1000), body: pinBody }
          : { kind: "frame", ...pinDraft, body: pinBody };
      await api(`/api/versions/${head.id}/pins`, { method: "POST", body: pin });
      setPinBody("");
      setPinDraft(null);
    });

  return (
    <section aria-label="Artboard" className="mt-4 rounded-[var(--radius-card)] border border-line bg-surface p-4">
      <div className="flex flex-wrap items-center gap-3">
        <SegmentedControl label="Format" value={format} options={options} onChange={setFormat} />
        {spec.ratio && (
          <label className="text-sm">
            <input type="checkbox" checked={grid} onChange={(e) => setGrid(e.target.checked)} className="mr-1" />
            Safe grid {SAFE_MARGIN * 100}%
          </label>
        )}
        <span className="ml-auto text-sm text-muted">{head ? `v${head.version}` : "no version yet"}</span>
        <button type="button" disabled={!undoTarget(mine)} onClick={undo} className="rounded-full border border-line px-3 py-1 text-sm disabled:opacity-40">
          Undo version
        </button>
      </div>

      {spec.ratio ? (
        <div
          ref={board}
          role="img"
          aria-label={`${spec.label} artboard${head ? `, version ${head.version}` : ""}`}
          onClick={(e) => {
            if (!head || format === "storyboard") return;
            const r = board.current!.getBoundingClientRect();
            setPinDraft(pinAt(r, e.clientX, e.clientY));
          }}
          style={{ aspectRatio: `${spec.ratio[0]} / ${spec.ratio[1]}` }}
          className="relative mx-auto mt-4 max-h-[60vh] max-w-full cursor-crosshair overflow-hidden rounded-lg bg-canvas"
        >
          <p className="absolute inset-0 grid place-items-center p-6 text-center text-sm text-muted">{head?.body ?? "Add a version to start"}</p>
          {grid && (
            <div
              aria-hidden
              className="pointer-events-none absolute border-2 border-dashed border-red-400/70"
              style={{ inset: `${SAFE_MARGIN * 100}%` }}
            />
          )}
          {headPins
            .filter((p) => p.kind === "frame")
            .map((p, i) => (
              <span
                key={p.id}
                title={p.body}
                className={`absolute -translate-x-1/2 -translate-y-1/2 rounded-full px-2 text-xs text-white ${
                  outsideSafeArea({ x: p.x!, y: p.y! }) ? "bg-red-600" : "bg-accent"
                }`}
                style={{ left: `${(p.x! / BP) * 100}%`, top: `${(p.y! / BP) * 100}%` }}
              >
                {i + 1}
              </span>
            ))}
          {pinDraft && (
            <span
              className="absolute h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full bg-amber-500"
              style={{ left: `${(pinDraft.x / BP) * 100}%`, top: `${(pinDraft.y / BP) * 100}%` }}
            />
          )}
        </div>
      ) : (
        <article className="mt-4 whitespace-pre-wrap rounded-lg bg-canvas p-4 text-sm">{head?.body ?? "Add a version to start"}</article>
      )}

      {head && spec.ratio !== null && (format === "storyboard" || pinDraft) && (
        <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
          {format === "storyboard" && (
            <label>
              At (s){" "}
              <input type="number" min={0} step={0.1} value={seconds} onChange={(e) => setSeconds(e.target.value)} className="w-20 rounded-lg border border-line px-2 py-1" />
            </label>
          )}
          <input value={pinBody} onChange={(e) => setPinBody(e.target.value)} placeholder="Comment" aria-label="Pin comment" className="min-w-0 flex-1 rounded-lg border border-line px-2 py-1" />
          <button type="button" disabled={!pinBody.trim()} onClick={addPin} className="rounded-full bg-accent px-3 py-1 text-white disabled:opacity-40">
            Pin
          </button>
        </div>
      )}
      {headPins.length > 0 && (
        <ol className="mt-3 list-decimal space-y-1 pl-5 text-sm">
          {headPins.map((p) => (
            <li key={p.id}>
              {p.kind === "timecode" ? `${timecode(p.timeMs ?? 0)} ` : ""}
              {p.body} <span className="text-muted">({p.author})</span>
            </li>
          ))}
        </ol>
      )}

      <div className="mt-4 border-t border-line pt-3">
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          rows={3}
          placeholder={format === "pr" ? "The copy of this version" : "What this version shows, or its asset"}
          aria-label="New version"
          className="w-full rounded-lg border border-line p-2 text-sm"
        />
        <button type="button" disabled={!draft.trim()} onClick={addVersion} className="mt-2 rounded-full border border-line px-3 py-1 text-sm disabled:opacity-40">
          Save as new version
        </button>
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-red-600">{error}</p>}
    </section>
  );
}
