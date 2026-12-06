import type { QueryState } from "@tanstack/react-query";

export type LiveState = "live" | "reconnecting" | "paused" | "offline";

export type LiveSignal = {
  transport: "stream" | "poll";
  updatedAt: number;
  failing: boolean;
  degraded: boolean;
  offline: boolean;
  paused: boolean;
  retryAt: number | null;
  pollMs: number | null;
};

export type LiveMachine = {
  state: LiveState;
  failingSince: number | null;
};

export const OFFLINE_AFTER_MS = 15_000;

export const INITIAL_LIVE: LiveMachine = { state: "live", failingSince: null };

export function stepLive(previous: LiveMachine, signal: LiveSignal, now: number): LiveMachine {
  if (signal.paused) return previous.state === "paused" && previous.failingSince === null ? previous : { state: "paused", failingSince: null };
  if (signal.failing) {
    const failingSince = previous.failingSince ?? now;
    const state: LiveState =
      signal.offline || previous.state === "offline" || now - failingSince >= OFFLINE_AFTER_MS ? "offline" : "reconnecting";
    return previous.state === state && previous.failingSince === failingSince ? previous : { state, failingSince };
  }
  if (signal.offline) return previous.state === "offline" ? previous : { state: "offline", failingSince: previous.failingSince ?? now };
  const state: LiveState = signal.degraded ? "reconnecting" : "live";
  return previous.state === state && previous.failingSince === null ? previous : { state, failingSince: null };
}

export function querySignal(state: QueryState<unknown, unknown>, pollMs: number | null): LiveSignal {
  const failing = state.fetchFailureCount > 0 || state.errorUpdatedAt > state.dataUpdatedAt;
  const trying = state.fetchStatus === "fetching";
  return {
    transport: "poll",
    updatedAt: state.dataUpdatedAt,
    failing,
    degraded: false,
    offline: state.fetchStatus === "paused",
    paused: false,
    retryAt: failing && !trying && pollMs !== null && state.errorUpdatedAt > 0 ? state.errorUpdatedAt + pollMs : null,
    pollMs,
  };
}

export function mergeSignals(signals: readonly LiveSignal[]): LiveSignal | null {
  if (signals.length === 0) return null;
  const [main] = signals;
  return { ...main, updatedAt: Math.max(...signals.map((signal) => signal.updatedAt)) };
}

export function secondsUntil(at: number | null, now: number): number | null {
  return at === null ? null : Math.max(0, Math.ceil((at - now) / 1000));
}

export function secondsSince(at: number, now: number): number {
  return Math.max(0, Math.floor((now - at) / 1000));
}
