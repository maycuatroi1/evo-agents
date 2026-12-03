import { and, asc, eq, gt, lt, sql } from "drizzle-orm";
import type { Db } from "@/db/client";
import { hubDeliveries } from "@/db/schema";
import { HUB_CHANNEL } from "./agui/notify";
import type { Subscriber } from "./agui/sse";
import type { EventBus, HubEvent } from "./events";

// The hub's webhook deliveries across replicas. The replica the hub's POST reaches stores the delivery (its id, the
// hub's, is the primary key: a retry that reaches another replica is still a duplicate) and notifies in the same
// transaction; every replica's relay hears the id, reads the row and publishes it on its own in-process bus, which
// its browsers' streams subscribe to.

export interface Publisher {
  /** False when the delivery was already seen. */
  publish(event: HubEvent, now?: number): boolean | Promise<boolean>;
}

const KEEP_DAYS = 7;

export function pgPublisher(db: Db): Publisher {
  return {
    async publish(event) {
      return db.transaction(async (tx) => {
        const rows = await tx
          .insert(hubDeliveries)
          .values({
            id: String(event.id),
            event: String(event.event),
            project: String(event.project ?? ""),
            createdAt: String(event.created_at ?? ""),
            data: event.data && typeof event.data === "object" ? event.data : {},
          })
          .onConflictDoNothing({ target: hubDeliveries.id })
          .returning({ id: hubDeliveries.id });
        if (!rows.length) return false;
        await tx.execute(sql`select pg_notify(${HUB_CHANNEL}, ${rows[0]!.id})`);
        await tx.delete(hubDeliveries).where(lt(hubDeliveries.receivedAt, sql`now() - make_interval(days => ${KEEP_DAYS})`));
        return true;
      });
    },
  };
}

const toEvent = (r: typeof hubDeliveries.$inferSelect): HubEvent => ({ id: r.id, event: r.event, project: r.project, created_at: r.createdAt, data: r.data });

/** Feed the replica's bus from the stored deliveries: each notified id, and after a lost connection what came in
 * meanwhile (the bus drops what it already published). */
export async function relayDeliveries(db: Db, notifier: Subscriber, bus: EventBus): Promise<() => void> {
  let since = new Date();
  return notifier.subscribe(HUB_CHANNEL, (payload) => {
    void (async () => {
      const rows = payload
        ? await db.select().from(hubDeliveries).where(eq(hubDeliveries.id, payload))
        : await db.select().from(hubDeliveries).where(and(gt(hubDeliveries.receivedAt, new Date(since.getTime() - 60_000)))).orderBy(asc(hubDeliveries.receivedAt)).limit(1000);
      for (const r of rows) {
        if (r.receivedAt > since) since = r.receivedAt;
        bus.publish(toEvent(r), r.receivedAt.getTime());
      }
    })().catch(() => {});
  });
}

const g = globalThis as unknown as { __wsRelays?: Map<string, Promise<unknown>> };

/** Start the replica's relay of an organization once. */
export function ensureRelay(org: string, db: Db, notifier: Subscriber, bus: EventBus): Promise<unknown> {
  const relays = (g.__wsRelays ??= new Map());
  let relay = relays.get(org);
  if (!relay) {
    relay = relayDeliveries(db, notifier, bus).catch((e) => {
      relays.delete(org);
      throw e;
    });
    relays.set(org, relay);
  }
  return relay;
}
