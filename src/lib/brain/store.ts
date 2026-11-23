import { asc, eq } from "drizzle-orm";
import type { Db, Tx } from "@/db/client";
import { bannedTerms, knowledgeLayers, leadershipStandards, spaces } from "@/db/schema";
import { brainHash, type Brain } from "./document";

export async function loadBrain(db: Db | Tx, space: { id: string; name: string }): Promise<Brain> {
  // One query after the other: a transaction is one connection, which runs a single query at a time.
  const layers = await db
    .select({ layer: knowledgeLayers.layer, title: knowledgeLayers.title, body: knowledgeLayers.body })
    .from(knowledgeLayers)
    .where(eq(knowledgeLayers.spaceId, space.id))
    .orderBy(asc(knowledgeLayers.layer));
  const banned = await db
    .select({ term: bannedTerms.term, reason: bannedTerms.reason })
    .from(bannedTerms)
    .where(eq(bannedTerms.spaceId, space.id))
    .orderBy(asc(bannedTerms.term));
  const standards = await db
    .select({ code: leadershipStandards.code, label: leadershipStandards.label, kind: leadershipStandards.kind, value: leadershipStandards.value })
    .from(leadershipStandards)
    .where(eq(leadershipStandards.spaceId, space.id))
    .orderBy(asc(leadershipStandards.code));
  return {
    name: space.name,
    layers,
    banned: banned.map((b) => (b.reason ? { term: b.term, reason: b.reason } : { term: b.term })),
    standards,
  };
}

/** Hold the space's row until the transaction ends: every write of a brain takes this lock first, so a read made
 * after it sees the last committed brain and nobody writes over it before this transaction is done. */
export async function lockBrain(tx: Tx, spaceId: string): Promise<void> {
  await tx.select({ id: spaces.id }).from(spaces).where(eq(spaces.id, spaceId)).for("update");
}

/** The brain changed after the one a write started from was read: the write would erase that change. */
export class BrainChanged extends Error {
  constructor() {
    super("the brain changed since it was read");
  }
}

/** Replace the space's brain with `brain`, in one transaction (a savepoint inside `db` when it is one): what it no
 * longer lists is gone. With `base`, the hash of the brain the new one was made from, it throws BrainChanged and
 * writes nothing when the brain is no longer that one, so a Curator approval or another save that landed after the
 * read is kept. */
export async function saveBrain(db: Db | Tx, spaceId: string, brain: Brain, base?: string): Promise<void> {
  await db.transaction(async (tx) => {
    await lockBrain(tx, spaceId);
    if (base !== undefined && brainHash(await loadBrain(tx, { id: spaceId, name: brain.name })) !== base) throw new BrainChanged();
    for (const l of brain.layers) {
      await tx
        .insert(knowledgeLayers)
        .values({ spaceId, layer: l.layer, title: l.title, body: l.body })
        .onConflictDoUpdate({ target: [knowledgeLayers.spaceId, knowledgeLayers.layer], set: { title: l.title, body: l.body } });
    }
    await tx.delete(bannedTerms).where(eq(bannedTerms.spaceId, spaceId));
    if (brain.banned.length) {
      await tx.insert(bannedTerms).values(brain.banned.map((b) => ({ spaceId, term: b.term, reason: b.reason ?? null })));
    }
    await tx.delete(leadershipStandards).where(eq(leadershipStandards.spaceId, spaceId));
    if (brain.standards.length) {
      await tx.insert(leadershipStandards).values(brain.standards.map((s) => ({ spaceId, ...s })));
    }
  });
}

export async function recordSync(db: Db, spaceId: string, hash: string, version: number): Promise<void> {
  await db
    .update(spaces)
    .set({ brainSyncedHash: hash, brainSyncedVersion: version, brainSyncedAt: new Date() })
    .where(eq(spaces.id, spaceId));
}
