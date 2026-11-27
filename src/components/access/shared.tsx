import type { ChipTone } from "@/components/ui/Chip";
import type { WorkspaceRole } from "@/lib/access/model";
import type { MessageKey } from "@/lib/i18n";

// What the tabs of the Access screen share: role chips, avatars and the field style.

export const ROLE_TONE: Record<WorkspaceRole, ChipTone> = { admin: "bad", author: "signal", reader: "neutral" };
export const roleKey = (r: WorkspaceRole) => `acc.role.${r}` as MessageKey;

/** A form field with a 44 px touch target. */
export const field = "min-h-11 rounded-[10px] border border-line-2 bg-field px-3 text-sm text-ink";

/** The small uppercase label over a group of fields or a column. */
export const label = "m-0 text-[11px] font-semibold uppercase tracking-[0.08em] text-ink-3";

const AVATAR = ["bg-signal-soft text-signal-ink", "bg-warn-soft text-warn", "bg-ok-soft text-ok", "bg-bad-soft text-bad", "bg-panel-2 text-ink"];

export function Avatar({ name, size = "sm" }: { name: string; size?: "sm" | "lg" }) {
  const parts = name.trim().split(/\s+/);
  const initials = ((parts[0]?.[0] ?? "") + (parts.length > 1 ? (parts[parts.length - 1]?.[0] ?? "") : "")).toUpperCase();
  const hue = [...name].reduce((n, c) => n + c.charCodeAt(0), 0) % AVATAR.length;
  return (
    <span
      aria-hidden
      className={`flex shrink-0 items-center justify-center rounded-full font-semibold ${AVATAR[hue]} ${size === "lg" ? "h-10 w-10 text-sm" : "h-8 w-8 text-[11px]"}`}
    >
      {initials}
    </span>
  );
}

export function when(iso: string): string {
  return iso.slice(0, 16).replace("T", " ");
}
