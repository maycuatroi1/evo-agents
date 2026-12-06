import { AUTONOMY_LEVELS, levelRank, type Mode, modeRank } from "@/components/data/autonomy";

import type { AutonomySettings, Level, PrefSet } from "./queries";

export const LEVELS: readonly Level[] = AUTONOMY_LEVELS;
export const CLASSES = ["K1", "K2", "K3", "K4", "K5", "K6", "K7", "K8", "K9", "K10", "K11", "K12"] as const;

const PRESET_ROWS: Record<Level, readonly Mode[]> = {
  A0: ["auto", "deny", "deny", "deny", "deny", "deny", "deny", "deny", "deny", "deny", "deny", "deny"],
  A1: ["auto", "auto", "auto", "auto", "ask", "deny", "auto", "deny", "deny", "deny", "deny", "deny"],
  A2: ["auto", "auto", "auto", "auto", "notify", "ask", "auto", "deny", "deny", "ask", "deny", "deny"],
  A3: ["auto", "auto", "auto", "auto", "auto", "notify", "auto", "ask", "ask", "ask", "ask", "deny"],
  A4: ["auto", "auto", "auto", "auto", "auto", "auto", "auto", "notify", "notify", "notify", "notify", "ask"],
  A5: ["auto", "auto", "auto", "auto", "auto", "auto", "auto", "auto", "auto", "auto", "auto", "auto"],
};

export function presetMode(level: Level, klass: string): Mode {
  const at = CLASSES.indexOf(klass as (typeof CLASSES)[number]);
  return PRESET_ROWS[level][at] ?? "auto";
}

export type Draft = { level: Level; classes: Record<string, string> };

export function draftOf(settings: AutonomySettings): Draft {
  return { level: settings.pref_level ?? "A5", classes: { ...settings.pref_classes } };
}

function overrides(draft: Draft): Record<string, string> {
  return Object.fromEntries(Object.entries(draft.classes).filter(([, mode]) => mode !== ""));
}

export function isChanged(settings: AutonomySettings, draft: Draft): boolean {
  const held = settings.pref_classes;
  const wanted = overrides(draft);
  if (draft.level !== (settings.pref_level ?? "A5")) return true;
  const keys = new Set([...Object.keys(held), ...Object.keys(wanted)]);
  return [...keys].some((klass) => held[klass] !== wanted[klass]);
}

export function prefBody(settings: AutonomySettings, draft: Draft): PrefSet {
  const wanted = overrides(draft);
  const dropped = Object.keys(settings.pref_classes).some((klass) => !(klass in wanted));
  return { level: draft.level, classes: wanted, reset: dropped };
}

export function levelAboveCeiling(settings: AutonomySettings, level: Level): boolean {
  return levelRank(level) > levelRank(settings.ceiling);
}

export function modeAboveCeiling(settings: AutonomySettings, klass: string, mode: string): boolean {
  const held = settings.classes[klass];
  return held ? modeRank(mode.split(":")[0] ?? mode) > modeRank(held.ceiling) : false;
}

export function loweredClasses(settings: AutonomySettings): string[] {
  return CLASSES.filter((klass) => settings.classes[klass]?.lowered);
}

export function figureCounts(settings: AutonomySettings, klass: string): Record<string, number> | null {
  const figures = settings.classes[klass]?.figures;
  if (!figures) return null;
  const found = Object.entries(figures).filter((entry): entry is [string, number] => typeof entry[1] === "number" && entry[1] > 0);
  return found.length > 0 ? Object.fromEntries(found) : {};
}
