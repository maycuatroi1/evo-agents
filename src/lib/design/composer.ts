// The two triggers of the composer: "@" calls an agent, "/" runs an action. Pure so the component and tests share it.

export interface Trigger {
  kind: "@" | "/";
  query: string;
  /** Index of the trigger character in the text. */
  start: number;
}

export interface ComposerAction {
  name: string;
  labelKey: "action.score" | "action.checkDlp" | "action.brief";
}

export const COMPOSER_ACTIONS: readonly ComposerAction[] = [
  { name: "score", labelKey: "action.score" },
  { name: "check-dlp", labelKey: "action.checkDlp" },
  { name: "brief", labelKey: "action.brief" },
];

/** The trigger the caret is in: "@" anywhere a word starts, "/" only at the start of a line. */
export function triggerAt(text: string, caret: number): Trigger | null {
  const before = text.slice(0, caret);
  const m = /(^|\s)([@/])([\w-]*)$/.exec(before);
  if (!m) return null;
  const kind = m[2] as "@" | "/";
  const start = before.length - m[3]!.length - 1;
  if (kind === "/" && start > 0 && text[start - 1] !== "\n") return null;
  return { kind, query: m[3]!, start };
}

/** Replace the trigger and its query with the full token and a space; the caret lands after it. */
export function insertToken(text: string, trigger: Trigger, token: string): { text: string; caret: number } {
  const end = trigger.start + 1 + trigger.query.length;
  const inserted = `${trigger.kind}${token} `;
  return { text: text.slice(0, trigger.start) + inserted + text.slice(end), caret: trigger.start + inserted.length };
}

/** Append a token typed from a quick chip, with a space before it when the text does not end in one. */
export function appendToken(text: string, token: string): string {
  return `${text}${text && !/\s$/.test(text) ? " " : ""}${token} `;
}

export function matches(query: string, ...names: string[]): boolean {
  const q = query.toLowerCase();
  return names.some((n) => n.toLowerCase().replace(/\s+/g, "").startsWith(q));
}
