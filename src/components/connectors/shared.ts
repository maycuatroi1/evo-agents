import type { ChipTone } from "@/components/ui/Chip";
import type { ConnectorStatus } from "@/lib/connectors/governance";
import type { ConnectorView } from "@/lib/connectors/overview";
import type { MessageKey } from "@/lib/i18n";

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
