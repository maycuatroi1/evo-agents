"use client";

import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

// The artifact pane beside the thread, on a wide screen: dragged or keyed wider or narrower between PANE_MIN and
// 60% of the window, folded to a rail and opened again. Its width and fold are this browser's convenience, kept in
// localStorage; without storage the pane opens at its default.

export const PANE_MIN = 320;
export const PANE_RAIL = 48;
const PANE_CAP = 960;

function paneMax(): number {
  if (typeof window === "undefined") return PANE_CAP;
  return Math.max(PANE_MIN, Math.min(PANE_CAP, Math.round(window.innerWidth * 0.6)));
}

const clamp = (w: number) => Math.min(paneMax(), Math.max(PANE_MIN, Math.round(w)));

interface PaneState {
  width: number;
  collapsed: boolean;
}

export function usePane(key: string, initial: number) {
  const [pane, setPane] = useState<PaneState>({ width: initial, collapsed: false });
  useEffect(() => {
    try {
      const raw = localStorage.getItem(key);
      if (!raw) return;
      const s = JSON.parse(raw) as Partial<PaneState>;
      setPane({ width: typeof s.width === "number" ? clamp(s.width) : initial, collapsed: s.collapsed === true });
    } catch {
      // Storage blocked or unreadable: the default stays.
    }
  }, [key, initial]);
  const update = useCallback(
    (next: Partial<PaneState>) =>
      setPane((cur) => {
        const out = { ...cur, ...next, width: clamp(next.width ?? cur.width) };
        try {
          localStorage.setItem(key, JSON.stringify(out));
        } catch {
          // Not kept: the pane still changes for this visit.
        }
        return out;
      }),
    [key],
  );
  /** Move the width by `delta` from what it is now, so presses that come before a render add up. */
  const nudge = useCallback(
    (delta: number) =>
      setPane((cur) => {
        const out = { ...cur, width: clamp(cur.width + delta) };
        try {
          localStorage.setItem(key, JSON.stringify(out));
        } catch {
          // Not kept: the pane still changes for this visit.
        }
        return out;
      }),
    [key],
  );
  return { ...pane, update, nudge, reset: () => update({ width: initial }) };
}

/** The drag handle on the pane's left edge: drag, arrow keys (Shift for bigger steps), Home and End; double-click resets. */
export function PaneHandle({
  width,
  onWidth,
  onNudge,
  onReset,
  label,
}: {
  width: number;
  onWidth: (w: number) => void;
  onNudge: (delta: number) => void;
  onReset: () => void;
  label: string;
}) {
  const drag = useRef<{ x: number; w: number } | null>(null);
  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    drag.current = { x: e.clientX, w: width };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (drag.current) onWidth(drag.current.w + (drag.current.x - e.clientX));
  };
  const onPointerUp = (e: PointerEvent<HTMLDivElement>) => {
    drag.current = null;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
  };
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? 64 : 16;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      onNudge(e.key === "ArrowLeft" ? step : -step);
    } else if (e.key === "Home" || e.key === "End") {
      e.preventDefault();
      onWidth(e.key === "Home" ? PANE_MIN : paneMax());
    }
  };
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      title={label}
      aria-valuemin={PANE_MIN}
      aria-valuemax={paneMax()}
      aria-valuenow={width}
      tabIndex={0}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onDoubleClick={onReset}
      onKeyDown={onKeyDown}
      className="group absolute inset-y-0 -left-[4px] z-20 hidden w-2 cursor-col-resize touch-none select-none outline-none lg:block"
    >
      <span aria-hidden className="absolute inset-y-0 left-[3px] w-[2px] transition-colors duration-150 group-hover:bg-signal/60 group-focus-visible:bg-signal group-active:bg-signal" />
    </div>
  );
}

export function PanelIcon({ open }: { open: boolean }) {
  return (
    <svg aria-hidden viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect width="18" height="18" x="3" y="3" rx="2" />
      <path d="M15 3v18" />
      {open ? <path d="m10 15-3-3 3-3" /> : <path d="m8 9 3 3-3 3" />}
    </svg>
  );
}

/** An icon button of the pane, without its display: the caller says when it shows (inline-flex). */
export const paneButton =
  "h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg text-ink-2 transition-colors duration-150 hover:bg-hover hover:text-ink";

/** The folded pane: a rail with the button that opens it and the name of the part it shows. */
export function PaneRail({ label, current, onExpand }: { label: string; current: string; onExpand: () => void }) {
  return (
    <div className="hidden h-full flex-col items-center gap-3 py-3 lg:flex">
      <button type="button" onClick={onExpand} aria-label={label} title={label} aria-expanded={false} className={`${paneButton} inline-flex`}>
        <PanelIcon open />
      </button>
      <button
        type="button"
        onClick={onExpand}
        tabIndex={-1}
        aria-hidden
        className="cursor-pointer text-[12px] font-semibold text-ink-2 [writing-mode:vertical-rl] hover:text-ink"
      >
        {current}
      </button>
    </div>
  );
}
