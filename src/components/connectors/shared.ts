import type { ChipTone } from "@/components/ui/Chip";
import type { ConnectorStatus } from "@/lib/connectors/governance";
import type { ConnectorView } from "@/lib/connectors/overview";
import type { CrewReapplied } from "@/lib/connectors/crew-sync";
import type { MessageKey, Translate } from "@/lib/i18n";

// What the parts of the Connectors screen share: the status chips, money and the field style.

export const STATUS: Record<ConnectorStatus, { key: MessageKey; tone: ChipTone }> = {
  live: { key: "conn.status.live", tone: "ok" },
  approval: { key: "conn.status.approval", tone: "warn" },
  key: { key: "conn.status.key", tone: "neutral" },
  off: { key: "conn.status.off", tone: "neutral" },
};

/** The status words of a card: a language model needs a provider account on the hub, not a key. */
export function statusKey(c: Pick<ConnectorView, "status" | "capability">): MessageKey {
  if (c.status === "key" && c.capability === "language") return "conn.status.keyHub";
  return STATUS[c.status].key;
}

export const usd = (n: number) => `${n.toLocaleString("en-US", { maximumFractionDigits: 2 })} USD`;

/** A form field with a 44 px touch target. */
export const field = "min-h-11 rounded-[10px] border border-line-2 bg-field px-3 text-sm text-ink";

/** What writing the crew profiles again did, after a governance change; bad when an agent is left with no model or a
 * space could not be written. Null when nothing was written. */
export function crewNote(t: Translate, crew: CrewReapplied | undefined): { text: string; bad: boolean } | null {
  if (!crew) return null;
  const parts = [t("conn.crew.reapplied", { n: crew.spaces })];
  if (crew.blocked.length) parts.push(t("conn.crew.blocked", { list: crew.blocked.join("; ") }));
  if (crew.failed.length) parts.push(t("conn.crew.failed", { list: crew.failed.join(", ") }));
  return { text: parts.join(". "), bad: crew.blocked.length > 0 || crew.failed.length > 0 };
}
