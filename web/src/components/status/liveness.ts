import { useCallback } from "react";

import { useClock } from "@/hooks/use-clock";

/**
 * Whether a run at work still says something: a run running, leased or verifying whose worker wrote no event for
 * QUIET_MINUTES reads "No event for 34m" in the attention tone wherever its state shows (the runs table, Today's In
 * flight, the run's header, Home's rail), through `StatusBadge`'s `quiet`. It is a hint for a person to look, not a state: the run keeps its state, the
 * hub sends no notice, and the next event makes it live again.
 */

/** As `QUIET_MINUTES` of evo_agents/hub/runs/core.py, which `evo-agents hub inbox` reads: change both together. */
export const QUIET_MINUTES = 30;
const QUIET_MS = QUIET_MINUTES * 60_000;

/** The states of a run whose worker should be writing events, as `LIVE_STATES` of evo_agents/hub/inbox.py. */
const WATCHED: ReadonlySet<string> = new Set(["running", "leased", "verifying"]);

export type Liveness =
  /** Still talking; `next` is when it turns quiet unless another event comes first. */
  | { kind: "live"; since: number; next: number }
  /** Silent for `ms` since `since`; `next` is when the minutes it shows go up by one. */
  | { kind: "quiet"; since: number; ms: number; next: number };

export type LivenessRun = {
  state: string;
  last_event_at?: string | null;
  started_at?: string | null;
  leased_at?: string | null;
};

/**
 * The liveness of `run` at `now` (ms), from its last event, else when it started or was leased; null for a run in
 * another state, one with no time to read, and one whose commands lane shows a background command running
 * (`background`), which can rightly say nothing for long.
 */
export function runLiveness(run: LivenessRun, now: number, { background = false }: { background?: boolean } = {}): Liveness | null {
  if (!WATCHED.has(run.state) || background) return null;
  const at = run.last_event_at ?? run.started_at ?? run.leased_at;
  const since = at ? Date.parse(at) : Number.NaN;
  if (Number.isNaN(since)) return null;
  const ms = Math.max(0, now - since);
  if (ms < QUIET_MS) return { kind: "live", since, next: since + QUIET_MS };
  return { kind: "quiet", since, ms, next: now + 60_000 - (ms % 60_000) };
}

/**
 * `runLiveness` of `run` in a component: null on the server and while the page hydrates, so the two renders agree,
 * then rendered again only at the time the result says it changes (its `next`), not every second.
 */
export function useRunLiveness(run: LivenessRun, { background = false }: { background?: boolean } = {}): Liveness | null {
  const { state, last_event_at: last = null, started_at: started = null, leased_at: leased = null } = run;
  const due = useCallback(
    (now: number) => runLiveness({ state, last_event_at: last, started_at: started, leased_at: leased }, now, { background })?.next ?? null,
    [state, last, started, leased, background],
  );
  const now = useClock(due);
  return now === null ? null : runLiveness(run, now, { background });
}
