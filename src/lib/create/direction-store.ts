import { and, desc, eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { isUniqueViolation } from "@/db/errors";
import { creativeSteps, deliverableVersions } from "@/db/schema";
import { briefDoc, alignChannels, designBriefMarkdown, keyMessageMarkdown, parseKeyMessage, planChannels, KEY_MESSAGE_DOC, type DesignBrief, type KeyMessage } from "./direction";
import type { FormatKey } from "./flow";
import { imcPlanOf } from "./imc";
import { nextVersion } from "./proofing";
import { versionsOf } from "./store";

// Reading and writing the campaign's direction documents (src/lib/create/direction.ts): the key message and the design
// briefs are `doc:` versions of the campaign, numbered with its deliverables so a version number never repeats.

/** The channels of the campaign's IMC plan (the Research step's `imcPlan`); none when it has no plan. */
export async function imcChannelsOf(db: Db, campaignId: string): Promise<string[]> {
  const [row] = await db
    .select({ payload: creativeSteps.payload })
    .from(creativeSteps)
    .where(and(eq(creativeSteps.campaignId, campaignId), eq(creativeSteps.step, "research")));
  return planChannels(imcPlanOf(row?.payload));
}

/** The live version of a document: the latest one not undone, or null. */
export async function headDoc(db: Db, campaignId: string, format: string) {
  const [row] = await db
    .select({ id: deliverableVersions.id, version: deliverableVersions.version, body: deliverableVersions.body })
    .from(deliverableVersions)
    .where(and(eq(deliverableVersions.campaignId, campaignId), eq(deliverableVersions.format, format), eq(deliverableVersions.reverted, false)))
    .orderBy(desc(deliverableVersions.version))
    .limit(1);
  return row ?? null;
}

/** The design brief of a format as the Visual task reads it: its live version's Markdown, or null. */
export async function designBriefText(db: Db, campaignId: string, format: FormatKey): Promise<string | null> {
  return (await headDoc(db, campaignId, briefDoc(format)))?.body?.trim() || null;
}

/** The text of the direction the other tasks' briefs carry: the live key message and, when the campaign has an IMC
 * plan, its channels. Empty when there is nothing yet. */
export async function directionText(db: Db, campaignId: string): Promise<string> {
  const [km, channels] = await Promise.all([headDoc(db, campaignId, KEY_MESSAGE_DOC), imcChannelsOf(db, campaignId)]);
  const parts: string[] = [];
  if (channels.length) parts.push(`IMC plan channels: ${channels.join(", ")}`);
  if (km?.body?.trim()) parts.push(km.body.trim());
  return parts.join("\n\n");
}

export type DocSaved = { ok: true; id: string; version: number } | { ok: false; status: number; error: string };

/** A new version of a document, the next number of the campaign. A body equal to the live one makes none. */
export async function saveDoc(db: Db, campaignId: string, by: string, format: string, body: string, note?: string): Promise<DocSaved> {
  const live = await headDoc(db, campaignId, format);
  if (live && live.body === body) return { ok: true, id: live.id, version: live.version };
  // Two saves at once may pick the same number: the unique index refuses the second, which tries once more.
  for (let attempt = 0; ; attempt++) {
    const version = nextVersion(await versionsOf(db, campaignId));
    try {
      const [row] = await db
        .insert(deliverableVersions)
        .values({ campaignId, version, format, body, note: note ?? null, createdBy: by })
        .returning({ id: deliverableVersions.id, version: deliverableVersions.version });
      return { ok: true, ...row! };
    } catch (e) {
      if (attempt > 0 || !isUniqueViolation(e)) throw e;
    }
  }
}

/** The key message the crew wrote, saved with the channels of the campaign's IMC plan when it has one. */
export async function saveCrewKeyMessage(db: Db, campaignId: string, by: string, km: KeyMessage) {
  const aligned = alignChannels(km, await imcChannelsOf(db, campaignId));
  return saveDoc(db, campaignId, by, KEY_MESSAGE_DOC, keyMessageMarkdown(aligned), "crew");
}

export async function saveCrewDesignBrief(db: Db, campaignId: string, by: string, brief: DesignBrief) {
  return saveDoc(db, campaignId, by, briefDoc(brief.format), designBriefMarkdown(brief), "crew");
}

/** The key message of a version body with the campaign's IMC channels applied, for a person's save. */
export async function alignedKeyMessageBody(db: Db, campaignId: string, body: string): Promise<string> {
  const km = parseKeyMessage(body);
  if (!km) return body;
  return keyMessageMarkdown(alignChannels(km, await imcChannelsOf(db, campaignId)));
}


