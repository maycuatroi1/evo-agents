import { useCallback } from "react";

import { useClock } from "@/hooks/use-clock";

export const QUIET_MINUTES = 30;
const QUIET_MS = QUIET_MINUTES * 60_000;

const WATCHED: ReadonlySet<string> = new Set(["running", "leased", "verifying"]);

export type Liveness =
  | { kind: "live"; since: number; next: number }
  | { kind: "quiet"; since: number; ms: number; next: number };

export type LivenessRun = {
  state: string;
  last_event_at?: string | null;
  started_at?: string | null;
  leased_at?: string | null;
};

export function runLiveness(run: LivenessRun, now: number, { background = false }: { background?: boolean } = {}): Liveness | null {
  if (!WATCHED.has(run.state) || background) return null;
  const at = run.last_event_at ?? run.started_at ?? run.leased_at;
  const since = at ? Date.parse(at) : Number.NaN;
  if (Number.isNaN(since)) return null;
  const ms = Math.max(0, now - since);
  if (ms < QUIET_MS) return { kind: "live", since, next: since + QUIET_MS };
  return { kind: "quiet", since, ms, next: now + 60_000 - (ms % 60_000) };
}

export function useRunLiveness(run: LivenessRun, { background = false }: { background?: boolean } = {}): Liveness | null {
  const { state, last_event_at: last = null, started_at: started = null, leased_at: leased = null } = run;
  const due = useCallback(
    (now: number) => runLiveness({ state, last_event_at: last, started_at: started, leased_at: leased }, now, { background })?.next ?? null,
    [state, last, started, leased, background],
  );
  const now = useClock(due);
  return now === null ? null : runLiveness(run, now, { background });
}
