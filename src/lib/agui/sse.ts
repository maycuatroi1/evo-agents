import { EventType, type AGUIEvent } from "@ag-ui/core";
import type { Db } from "@/db/client";
import { HUB_CHANNEL, THREAD_CHANNEL } from "./notify";
import { eventsAfter, snapshotOf } from "./store";

// A thread's AG-UI events as Server-Sent Events. Each frame's `id` is the event's seq in the thread and its `data`
// the event, as AG-UI's HTTP transport reads it. A first connection gets a STATE_SNAPSHOT and a MESSAGES_SNAPSHOT as
// of the latest seq, then every event after it; a reconnection (Last-Event-ID, or `?after=`) gets the events after the
// seq it names, from the stored log. `?after=0` replays the whole log, as an audit reads it.

export interface Subscriber {
  subscribe(channel: string, listener: (payload: string) => void): Promise<() => void>;
}

export interface ThreadStreamOptions {
  db: Db;
  notifier: Subscriber;
  threadId: string;
  /** The seq the client has, or null for a client that has nothing yet. */
  after: number | null;
  signal?: AbortSignal;
  /** How often it looks again with no notification, and reads the hub's runs (`tick`). */
  pollMs?: number;
  pingMs?: number;
  /** Reads the hub's runs of the thread; its events come back through the log. Its failures are ignored. */
  tick?: () => Promise<void>;
}

export function frame(seq: number, event: AGUIEvent): string {
  return `id: ${seq}\ndata: ${JSON.stringify(event)}\n\n`;
}

/** The seq a client resumes after: Last-Event-ID wins over `?after=`; null when it names none. */
export function resumeAfter(req: Request): number | null {
  const raw = req.headers.get("last-event-id") ?? new URL(req.url).searchParams.get("after");
  if (raw === null || !/^\d{1,10}$/.test(raw.trim())) return null;
  return Number(raw.trim());
}

export function threadStream(o: ThreadStreamOptions): ReadableStream<Uint8Array> {
  const enc = new TextEncoder();
  let closed = false;
  const cleanups: (() => void)[] = [];
  const stop = () => {
    if (closed) return;
    closed = true;
    for (const c of cleanups.splice(0)) c();
  };
  // What is set up after the stream stopped (an abort or cancel during an await below) is undone at once.
  const onStop = (c: () => void) => (closed ? c() : cleanups.push(c));
  return new ReadableStream<Uint8Array>({
    async start(controller) {
      const send = (chunk: string) => {
        if (closed) return;
        try {
          controller.enqueue(enc.encode(chunk));
        } catch {
          stop();
        }
      };
      let cursor = 0;
      let pumping = false;
      let again = false;
      const pump = async () => {
        if (pumping) {
          again = true;
          return;
        }
        pumping = true;
        try {
          do {
            again = false;
            for (;;) {
              const rows = await eventsAfter(o.db, o.threadId, cursor);
              for (const r of rows) {
                if (closed) return;
                send(frame(r.seq, r.event));
                cursor = r.seq;
              }
              if (rows.length < 500) break;
            }
          } while (again && !closed);
        } catch {
          // the next notification or tick tries again from the same cursor
        } finally {
          pumping = false;
        }
      };
      let ticking = false;
      const tick = async () => {
        if (!o.tick || ticking || closed) return;
        ticking = true;
        try {
          await o.tick();
        } catch {
          // a hub that does not answer now is read again at the next tick
        } finally {
          ticking = false;
        }
      };
      const aborted = () => {
        stop();
        try {
          controller.close();
        } catch {
          // already closed
        }
      };
      if (o.signal?.aborted) return aborted();
      o.signal?.addEventListener("abort", aborted);
      onStop(
        await o.notifier.subscribe(THREAD_CHANNEL, (payload) => {
          if (payload === "" || payload.startsWith(`${o.threadId}:`)) void pump();
        }),
      );
      if (o.tick) onStop(await o.notifier.subscribe(HUB_CHANNEL, () => void tick()));
      if (o.after === null) {
        const snap = await snapshotOf(o.db, o.threadId);
        send(frame(snap.seq, { type: EventType.STATE_SNAPSHOT, snapshot: snap.state, timestamp: Date.now() }));
        send(frame(snap.seq, { type: EventType.MESSAGES_SNAPSHOT, messages: snap.messages, timestamp: Date.now() }));
        cursor = snap.seq;
      } else cursor = o.after;
      await pump();
      const poll = setInterval(() => void tick().then(pump), o.pollMs ?? 5000);
      const ping = setInterval(() => send(": ping\n\n"), o.pingMs ?? 15_000);
      onStop(() => clearInterval(poll));
      onStop(() => clearInterval(ping));
      void tick().then(pump);
    },
    cancel() {
      stop();
    },
  });
}

export const SSE_HEADERS = { "Content-Type": "text/event-stream", "Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no" };
