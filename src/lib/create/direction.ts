import { FORMATS, FORMAT_KEYS, type FormatKey } from "./flow";
import { answerJson, type ImcPlan } from "./imc";

// The creative direction of a campaign, two kinds of document the Translate step makes: the key message (the main
// message, then what is said to each audience and on each channel) and, for every visual format, a design brief
// (goal, key message, what must be in it, layout, colors, type, do and do not, the legal line). Each is kept as
// versions of the campaign like a deliverable (`deliverable_versions`, a `doc:` format), so it has numbered versions
// and review pins; its body is Markdown with fixed English headings, which is both what the desk shows and what the
// app reads back. When the campaign has an IMC plan, the channels of the key message are the plan's channels.

export const KEY_MESSAGE_DOC = "doc:key-message";
export const BRIEF_DOC_PREFIX = "doc:brief:";
export const briefDoc = (format: FormatKey) => `${BRIEF_DOC_PREFIX}${format}`;

/** Whether a version's format is one of these documents, not a deliverable of a SOP. */
export const isDocFormat = (format: string) => format.startsWith("doc:");

export type DocRef = { kind: "key-message" } | { kind: "brief"; format: FormatKey };

/** What a `doc:` format names, or null for any other string. */
export function docRefOf(format: string): DocRef | null {
  if (format === KEY_MESSAGE_DOC) return { kind: "key-message" };
  if (format.startsWith(BRIEF_DOC_PREFIX)) {
    const f = format.slice(BRIEF_DOC_PREFIX.length);
    const known = FORMAT_KEYS.find((k) => k === f);
    return known ? { kind: "brief", format: known } : null;
  }
  return null;
}

/** Whether a crew task writes one of these documents: its answer is not a deliverable. */
export const isDirectionTask = (key: string) => key === "key-message" || key.startsWith("design-brief-");

/** The formats that have a design brief: the visual ones; the copy has the key message. */
export const BRIEF_FORMATS = FORMATS.filter((f) => f.key !== "pr").map((f) => f.key) as FormatKey[];

const MAX_TEXT = 1500;
const MAX_LIST = 30;

export interface KeyMessage {
  main: string;
  audiences: { audience: string; message: string }[];
  channels: { channel: string; message: string }[];
}

export interface DesignBrief {
  format: FormatKey;
  goal: string;
  keyMessage: string;
  mandatory: string[];
  layout: string;
  colors: string;
  typography: string;
  dos: string[];
  donts: string[];
  legal: string;
}

/** The headings of a design brief, in the order they are written; each is a field of `DesignBrief`. */
export const BRIEF_SECTIONS = [
  { key: "goal", heading: "Goal", list: false },
  { key: "keyMessage", heading: "Key message", list: false },
  { key: "mandatory", heading: "Must include", list: true },
  { key: "layout", heading: "Layout", list: false },
  { key: "colors", heading: "Colors", list: false },
  { key: "typography", heading: "Typography", list: false },
  { key: "dos", heading: "Do", list: true },
  { key: "donts", heading: "Do not", list: true },
  { key: "legal", heading: "Legal line", list: false },
] as const satisfies readonly { key: keyof DesignBrief; heading: string; list: boolean }[];

export const KEY_MESSAGE_SECTIONS = ["Main message", "By audience", "By channel"] as const;

// ---- reading an answer -----------------------------------------------------------------------------------------

const obj = (v: unknown): Record<string, unknown> => (typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : {});
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const str = (v: unknown, max = MAX_TEXT): string => (typeof v === "string" ? v.trim().slice(0, max) : typeof v === "number" ? String(v) : "");
const lines = (v: unknown): string[] =>
  (Array.isArray(v) ? v : typeof v === "string" ? v.split(/\r?\n/) : [])
    .map((x) => str(x).replace(/^[-*]\s+/, ""))
    .filter(Boolean)
    .slice(0, MAX_LIST);

const norm = (s: string) => s.normalize("NFC").toLowerCase().replace(/\s+/g, " ").trim();

/** The key message a crew answer ends with (one json block), or null when it has no main message. */
export function keyMessageFromAnswer(output: string): KeyMessage | null {
  const j = answerJson(output);
  if (!j) return null;
  const main = str(j.main ?? j.mainMessage ?? j.main_message);
  if (!main) return null;
  const pairs = (v: unknown, a: string, b: string) =>
    arr(v)
      .map((x) => ({ [a]: str(obj(x)[a]).slice(0, 200), [b]: str(obj(x)[b]) }))
      .filter((x) => x[a]) as Record<string, string>[];
  return {
    main,
    audiences: pairs(j.audiences, "audience", "message").map((x) => ({ audience: x.audience!, message: x.message! })).slice(0, MAX_LIST),
    channels: pairs(j.channels, "channel", "message").map((x) => ({ channel: x.channel!, message: x.message! })).slice(0, MAX_LIST),
  };
}

/** The design brief of `format` a crew answer ends with, or null when it says neither goal nor layout. */
export function designBriefFromAnswer(output: string, format: FormatKey): DesignBrief | null {
  const j = answerJson(output);
  if (!j) return null;
  const brief: DesignBrief = {
    format,
    goal: str(j.goal),
    keyMessage: str(j.keyMessage ?? j.key_message),
    mandatory: lines(j.mandatory ?? j.mustInclude),
    layout: str(j.layout),
    colors: str(j.colors ?? j.color),
    typography: str(j.typography ?? j.type),
    dos: lines(j.dos ?? j.do),
    donts: lines(j.donts ?? j.dont),
    legal: str(j.legal ?? j.legalLine),
  };
  return brief.goal || brief.layout ? brief : null;
}

// ---- IMC channels ------------------------------------------------------------------------------------------------

/** The names of the channels of an IMC plan, in the plan's order. */
export function planChannels(plan: Pick<ImcPlan, "channels"> | null | undefined): string[] {
  return (plan?.channels ?? []).map((c) => c.name);
}

/** The key message with its channels set to the plan's: one entry per plan channel in the plan's order, the message
 * written for it kept (matched by name), a channel nothing was written for left empty, and a channel the plan does
 * not have dropped. No plan channels: unchanged. */
export function alignChannels(km: KeyMessage, channels: readonly string[]): KeyMessage {
  if (channels.length === 0) return km;
  return { ...km, channels: channels.map((name) => ({ channel: name, message: km.channels.find((c) => norm(c.channel) === norm(name))?.message ?? "" })) };
}

/** The plan channels a key message has no message for: what is still to write. */
export function channelsMissing(km: KeyMessage, channels: readonly string[]): string[] {
  return channels.filter((name) => !km.channels.find((c) => norm(c.channel) === norm(name))?.message);
}

// ---- Markdown, to show and to read back -------------------------------------------------------------------------

const para = (s: string) => s || "_(empty)_";
const bullets = (xs: string[]) => (xs.length ? xs.map((x) => `- ${x}`).join("\n") : "_(empty)_");
const pairList = (xs: { a: string; b: string }[]) => (xs.length ? xs.map((x) => `- **${x.a}**: ${x.b || "_(empty)_"}`).join("\n") : "_(empty)_");

export function keyMessageMarkdown(km: KeyMessage): string {
  return [
    "# Key message",
    `## ${KEY_MESSAGE_SECTIONS[0]}\n${para(km.main)}`,
    `## ${KEY_MESSAGE_SECTIONS[1]}\n${pairList(km.audiences.map((x) => ({ a: x.audience, b: x.message })))}`,
    `## ${KEY_MESSAGE_SECTIONS[2]}\n${pairList(km.channels.map((x) => ({ a: x.channel, b: x.message })))}`,
  ].join("\n\n");
}

export function designBriefMarkdown(b: DesignBrief): string {
  const label = FORMATS.find((f) => f.key === b.format)?.label ?? b.format;
  const parts = BRIEF_SECTIONS.map((s) => `## ${s.heading}\n${s.list ? bullets(b[s.key] as string[]) : para(b[s.key] as string)}`);
  return [`# Design brief: ${label}`, ...parts].join("\n\n");
}

/** The sections of a document: heading to the lines under it. */
function sectionsOf(md: string): Map<string, string> {
  const out = new Map<string, string>();
  let cur: string | null = null;
  let buf: string[] = [];
  const flush = () => {
    if (cur !== null) out.set(norm(cur), buf.join("\n").trim());
  };
  for (const line of md.split(/\r?\n/)) {
    const h = /^##\s+(.+?)\s*$/.exec(line);
    if (h) {
      flush();
      cur = h[1]!;
      buf = [];
    } else if (cur !== null) buf.push(line);
  }
  flush();
  return out;
}

const text = (s: string | undefined) => (!s || /^_\(empty\)_$/.test(s.trim()) ? "" : s.trim().slice(0, MAX_TEXT));
const items = (s: string | undefined): string[] =>
  text(s)
    .split(/\r?\n/)
    .map((l) => l.replace(/^\s*[-*]\s+/, "").trim())
    .filter((l) => l && !/^_\(empty\)_$/.test(l))
    .slice(0, MAX_LIST);
function pairs(s: string | undefined): { a: string; b: string }[] {
  return items(s).map((l) => {
    const m = /^\*\*(.+?)\*\*\s*:\s*(.*)$/.exec(l) ?? /^([^:]{1,200}):\s*(.*)$/.exec(l);
    const b = (m ? m[2]! : "").trim();
    return { a: (m ? m[1]! : l).trim(), b: /^_\(empty\)_$/.test(b) ? "" : b };
  });
}

/** The key message written in a body, or null when it has no main message. */
export function parseKeyMessage(md: string | null | undefined): KeyMessage | null {
  if (!md) return null;
  const s = sectionsOf(md);
  const main = text(s.get(norm(KEY_MESSAGE_SECTIONS[0])));
  if (!main) return null;
  return {
    main,
    audiences: pairs(s.get(norm(KEY_MESSAGE_SECTIONS[1]))).map((x) => ({ audience: x.a, message: x.b })),
    channels: pairs(s.get(norm(KEY_MESSAGE_SECTIONS[2]))).map((x) => ({ channel: x.a, message: x.b })),
  };
}

/** The design brief written in a body for `format`, or null when it is empty. */
export function parseDesignBrief(md: string | null | undefined, format: FormatKey): DesignBrief | null {
  if (!md) return null;
  const s = sectionsOf(md);
  const b = { format } as Record<string, unknown>;
  for (const sec of BRIEF_SECTIONS) b[sec.key] = sec.list ? items(s.get(norm(sec.heading))) : text(s.get(norm(sec.heading)));
  const brief = b as unknown as DesignBrief;
  return brief.goal || brief.layout ? brief : null;
}

/** The sections of a design brief with nothing in them. */
export function briefGaps(b: DesignBrief): string[] {
  return BRIEF_SECTIONS.filter((s) => (s.list ? (b[s.key] as string[]).length === 0 : !b[s.key])).map((s) => s.heading);
}

// ---- what the crew is asked ---------------------------------------------------------------------------------------

export function keyMessageInstructions(channels: readonly string[] = []): string {
  return (
    "Write the key message of the campaign: one main message, what is said to each audience group, and what is said on each channel. " +
    "Say each in the brand's voice, without a banned term, and keep every claim inside the brief's mandatory items. " +
    (channels.length
      ? `The channels are the ones of the IMC plan, no others: ${channels.join(", ")}. Write one message for each of them. `
      : "") +
    'End with one ```json block: {"main": "...", "audiences": [{"audience": "...", "message": "..."}], "channels": [{"channel": "...", "message": "..."}]}.'
  );
}

export function designBriefInstructions(format: FormatKey): string {
  const label = FORMATS.find((f) => f.key === format)?.label ?? format;
  return (
    `Write the design brief of the ${label} for the designer: the goal, the key message it carries, what must be in it, the layout, the colors, the typography, what to do and not to do, and the legal line the format needs. ` +
    "Use the key message of the crew and the brand brain; name colors and fonts the brand uses. " +
    'End with one ```json block: {"goal": "...", "keyMessage": "...", "mandatory": ["..."], "layout": "...", "colors": "...", "typography": "...", "dos": ["..."], "donts": ["..."], "legal": "..."}.'
  );
}

/** What the Visual task reads before it builds the image prompt: the design brief of its format, as Markdown. */
export function visualBriefSection(markdown: string): string {
  return `Read this design brief first; build the image prompt from it.\n\n${markdown}`;
}
