"use client";

import type { Route } from "next";

import { characterKeyBlocked, comboText, type KeyPart, type ModifierKey } from "@/lib/keyboard";

import { type NavLabel } from "./nav";

export type ShortcutId =
  | "palette" | "search" | "help" | "sidebar" | "close"
  | "goToday" | "goInbox" | "goPlans" | "goRuns" | "goCurator" | "goWorkers"
  | "dispatch" | "send" | "chatSend" | "chatLine" | "nextItem" | "previousItem";

type ShortcutGroup = "general" | "goto" | "actions";

export type Shortcut = {
  id: ShortcutId;
  group: ShortcutGroup;
  keys: readonly (readonly KeyPart[])[];
  single: boolean;
  where?: "project" | "writer" | "chat" | "inbox";
};

export const SHORTCUTS: readonly Shortcut[] = [
  { id: "palette", group: "general", keys: [["mod", "k"]], single: false },
  { id: "search", group: "general", keys: [["/"]], single: true },
  { id: "help", group: "general", keys: [["?"]], single: true },
  { id: "sidebar", group: "general", keys: [["mod", "b"]], single: false },
  { id: "close", group: "general", keys: [["esc"]], single: false },
  { id: "dispatch", group: "actions", keys: [["d"]], single: true, where: "writer" },
  { id: "send", group: "actions", keys: [["mod", "enter"]], single: false },
  { id: "chatSend", group: "actions", keys: [["enter"]], single: false, where: "chat" },
  { id: "chatLine", group: "actions", keys: [["shift", "enter"]], single: false, where: "chat" },
  { id: "nextItem", group: "actions", keys: [["j"]], single: true, where: "inbox" },
  { id: "previousItem", group: "actions", keys: [["k"]], single: true, where: "inbox" },
  { id: "goToday", group: "goto", keys: [["g"], ["h"]], single: true },
  { id: "goInbox", group: "goto", keys: [["g"], ["i"]], single: true },
  { id: "goPlans", group: "goto", keys: [["g"], ["p"]], single: true, where: "project" },
  { id: "goRuns", group: "goto", keys: [["g"], ["r"]], single: true, where: "project" },
  { id: "goCurator", group: "goto", keys: [["g"], ["c"]], single: true, where: "project" },
  { id: "goWorkers", group: "goto", keys: [["g"], ["w"]], single: true },
];

export const BY_ID = Object.fromEntries(SHORTCUTS.map((entry) => [entry.id, entry])) as Record<ShortcutId, Shortcut>;

export const COLUMNS: readonly (readonly ShortcutGroup[])[] = [["general", "actions"], ["goto"]];

export function strokeTexts(id: ShortcutId, modifier: ModifierKey | null): string[] {
  return BY_ID[id].keys.map((stroke) => comboText(stroke, modifier));
}

export function shortcutText(id: ShortcutId, modifier: ModifierKey | null): string {
  return strokeTexts(id, modifier).join(" ");
}

const LEAD = "g";
export const LEAD_MS = 1_000;
export const HINT_MS = 400;

export type GoKey = "h" | "i" | "p" | "r" | "c" | "w";

export const GO: Record<GoKey, { id: ShortcutId; label: NavLabel } & ({ href: Route } | { segment: string })> = {
  h: { id: "goToday", label: "today", href: "/today" },
  i: { id: "goInbox", label: "inbox", href: "/inbox" },
  p: { id: "goPlans", label: "plans", segment: "plans" },
  r: { id: "goRuns", label: "runs", segment: "runs" },
  c: { id: "goCurator", label: "curator", segment: "curator" },
  w: { id: "goWorkers", label: "workers", href: "/workers" },
};

export const NAV_SHORTCUTS: Partial<Record<NavLabel, ShortcutId>> = Object.fromEntries(
  Object.values(GO).map((target) => [target.label, target.id]),
);

function isGoKey(letter: string): letter is GoKey {
  return letter in GO;
}

function letterOf(event: Pick<KeyboardEvent, "key" | "code">): string | null {
  if (/^[a-z]$/i.test(event.key)) return event.key.toLowerCase();
  if (event.key.length === 1 && /^Key[A-Z]$/.test(event.code ?? "")) return event.code.slice(3).toLowerCase();
  return null;
}

export type KeyAction = { kind: "lead" } | { kind: "go"; key: GoKey } | { kind: "dispatch" } | { kind: "help" } | null;

type KeyEvent = Pick<
  KeyboardEvent,
  "key" | "code" | "shiftKey" | "defaultPrevented" | "isComposing" | "repeat" | "ctrlKey" | "metaKey" | "altKey" | "target"
>;

export function readKey(event: KeyEvent, afterLead: boolean): KeyAction {
  if (characterKeyBlocked(event)) return null;
  if (event.key === "?") return { kind: "help" };
  if (event.shiftKey) return null;
  const letter = letterOf(event);
  if (letter === null) return null;
  if (afterLead && isGoKey(letter)) return { kind: "go", key: letter };
  if (letter === LEAD) return { kind: "lead" };
  if (letter === "d") return { kind: "dispatch" };
  return null;
}
