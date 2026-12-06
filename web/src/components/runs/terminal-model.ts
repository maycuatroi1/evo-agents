import type { Run, RunState } from "./queries";
import type { RunViewer } from "./run-model";

export const TERMINAL_OPEN_STATES = ["leased", "running", "interactive"] as const satisfies readonly RunState[];
export const SESSION_MAX_AGE_MS = 12 * 60 * 60 * 1000;
export const MAX_FRAME_BYTES = 64 * 1024;
export const MAX_SIZE = 1000;

export const FRAME_INPUT = 0;
export const FRAME_OUTPUT = 1;
export const FRAME_RESIZE = 2;

export function isOpenState(state: string): boolean {
  return (TERMINAL_OPEN_STATES as readonly string[]).includes(state);
}

// Who sees the tab.

export type TerminalWorker = { id: number; owner: string; allow_web_terminal: boolean };

export function terminalAccess(
  run: Pick<Run, "state" | "dispatched_by" | "worker_id">,
  viewer: Pick<RunViewer, "login"> | null,
  worker: TerminalWorker | null | undefined,
): { open: boolean } | null {
  if (!viewer || viewer.login !== run.dispatched_by) return null;
  if (!worker || run.worker_id === null || worker.id !== run.worker_id) return null;
  if (worker.owner !== viewer.login || !worker.allow_web_terminal) return null;
  return { open: isOpenState(run.state) };
}

export function sessionTooOld(createdAt: string | null | undefined, now: number | null): boolean {
  if (!createdAt || now === null) return false;
  const created = Date.parse(createdAt);
  return Number.isFinite(created) && now - created >= SESSION_MAX_AGE_MS;
}

export function sessionHours(createdAt: string, now: number): number {
  return Math.max(0, Math.floor((now - Date.parse(createdAt)) / 3_600_000));
}

// The wire.

export function terminalUrl(location: Pick<Location, "protocol" | "host">, project: string, runId: number): string {
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  return `${scheme}//${location.host}/v1/projects/${encodeURIComponent(project)}/runs/${runId}/terminal`;
}

export function clampSize(cols: number, rows: number): { cols: number; rows: number } {
  const clamp = (value: number) => Math.min(MAX_SIZE, Math.max(1, Math.floor(Number.isFinite(value) ? value : 1)));
  return { cols: clamp(cols), rows: clamp(rows) };
}

export function helloMessage(csrf: string, cols: number, rows: number): string {
  return JSON.stringify({ csrf, ...clampSize(cols, rows) });
}

const encoder = new TextEncoder();

export function inputFrames(data: string | Uint8Array): Uint8Array[] {
  const bytes = typeof data === "string" ? encoder.encode(data) : data;
  const room = MAX_FRAME_BYTES - 1;
  const frames: Uint8Array[] = [];
  for (let start = 0; start < bytes.length; start += room) {
    const part = bytes.subarray(start, start + room);
    const frame = new Uint8Array(part.length + 1);
    frame[0] = FRAME_INPUT;
    frame.set(part, 1);
    frames.push(frame);
  }
  return frames;
}

export function resizeFrame(cols: number, rows: number): Uint8Array {
  const size = clampSize(cols, rows);
  const frame = new Uint8Array(5);
  const view = new DataView(frame.buffer);
  frame[0] = FRAME_RESIZE;
  view.setUint16(1, size.cols);
  view.setUint16(3, size.rows);
  return frame;
}

export function outputPayload(data: unknown): Uint8Array | null {
  if (!(data instanceof ArrayBuffer) || data.byteLength === 0) return null;
  const bytes = new Uint8Array(data);
  return bytes[0] === FRAME_OUTPUT ? bytes.subarray(1) : null;
}

// How a session ended.

export const CLOSE_NORMAL = 1000;
export const CLOSE_GOING_AWAY = 1001;
export const CLOSE_UNSUPPORTED = 1003;
export const CLOSE_ABNORMAL = 1006; // the browser's code for a connection lost without a close frame
export const CLOSE_TOO_BIG = 1009;
export const CLOSE_UNAVAILABLE = 1011;
export const CLOSE_UNAUTHENTICATED = 4401;
export const CLOSE_FORBIDDEN = 4403;
export const CLOSE_TIMEOUT = 4408;
export const CLOSE_BUSY = 4409;
export const CLOSE_UPGRADE = 4426;

export type CloseKind =
  | "closed" // the person pressed Disconnect
  | "ended" // the worker's end left, or the session ended there
  | "shutdown"
  | "protocol"
  | "lost"
  | "unavailable"
  | "signIn" // no live session (4401), or one older than 12 hours (4403)
  | "forbidden"
  | "timeout"
  | "busy"
  | "upgrade";

export function closeKind(code: number, { closedByUser = false, sessionOld = false } = {}): CloseKind {
  if (closedByUser) return "closed";
  switch (code) {
    case CLOSE_NORMAL:
      return "ended";
    case CLOSE_GOING_AWAY:
      return "shutdown";
    case CLOSE_UNSUPPORTED:
    case CLOSE_TOO_BIG:
      return "protocol";
    case CLOSE_UNAVAILABLE:
      return "unavailable";
    case CLOSE_UNAUTHENTICATED:
      return "signIn";
    case CLOSE_FORBIDDEN:
      return sessionOld ? "signIn" : "forbidden";
    case CLOSE_TIMEOUT:
      return "timeout";
    case CLOSE_BUSY:
      return "busy";
    case CLOSE_UPGRADE:
      return "upgrade";
    default:
      return "lost";
  }
}
