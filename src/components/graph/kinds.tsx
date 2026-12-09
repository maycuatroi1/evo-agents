import type { MessageKey } from "@/lib/i18n";
import { KIND_KEYS } from "@/lib/kg/kinds";
import type { Kind } from "@/lib/kg/kinds";

// How each node kind is drawn: a colour of the graphic tokens and a shape, so kinds stay apart without the colour,
// and the name of the kind always in text next to it.

interface Look {
  color: string;
  radius: string;
  rotate: boolean;
}

const L = (color: string, radius: string, rotate = false): Look => ({ color, radius, rotate });

const LOOK: Record<Kind, Look> = {
  BrandSpace: L("var(--ink-2)", "50%"),
  Campaign: L("var(--a-lead)", "2px"),
  Artifact: L("var(--paper)", "1px"),
  Insight: L("var(--a-copy)", "1px", true),
  Audience: L("var(--a-prod)", "50%"),
  BrainRule: L("var(--a-brand)", "2px"),
  Approval: L("var(--ok)", "50%"),
  TeamMember: L("var(--ink-2)", "50%"),
  Agent: L("var(--a-visual)", "3px"),
  Research: L("var(--a-comp)", "2px", true),
  Brief: L("var(--a-lead)", "50%", true),
  Angle: L("var(--a-copy)", "2px"),
  Asset: L("var(--paper)", "50%"),
};

export function kindKeys(kind: Kind): { one: MessageKey; many: MessageKey } {
  return KIND_KEYS[kind];
}

/** The mark of a kind; decorative, the kind's name goes next to it. */
export function KindMark({ kind, size = 10, locked = false }: { kind: Kind; size?: number; locked?: boolean }) {
  const look = LOOK[kind];
  return (
    <span
      aria-hidden
      data-kind={kind}
      className="inline-block shrink-0"
      style={{
        width: size,
        height: size,
        borderRadius: look.radius,
        transform: look.rotate ? "rotate(45deg) scale(0.85)" : undefined,
        background: locked ? "transparent" : look.color,
        border: locked ? `1.5px dashed ${look.color}` : undefined,
      }}
    />
  );
}
