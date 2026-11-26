import { DEFAULT_SHOT_MS, MAX_EXTEND_MS, layout, shotIndexAt, type Timeline } from "./timeline";

// What a message to the crew on the Video screen asks for. The screen's composer says "tell the crew what to change,
// at which second": the message names a shot ("shot 3", "cảnh 3") or a time ("ở giây 7", "7s", "00:07.5"), or else
// means the shot under the playhead, and a verb in Vietnamese or English picks the work. Anything else is a note the
// crew pins at that second. Deterministic on purpose: the same words always do the same thing, and nothing leaves
// the app to understand them.

export type VideoCommand =
  | { op: "build" }
  | { op: "generate"; brief: string }
  | { op: "extend"; shotId: string; ms: number }
  | { op: "replace"; shotId: string; instruction: string }
  | { op: "voice"; shotIds: string[] | null }
  | { op: "pin"; atMs: number; body: string };

const fold = (s: string) => s.normalize("NFC").toLowerCase();
const num = (s: string) => Number(s.replace(",", "."));

/** A "+1.5 s", "thêm 2 giây" or "by 1.5 s" amount of time, in ms. */
function amountOf(text: string): { ms: number; rest: string } | null {
  const re = /(?:\+\s*|thêm\s+|by\s+|more\s+)(\d{1,2}(?:[.,]\d{1,2})?)\s*(?:s\b|sec\b|secs\b|seconds?\b|giây)/iu;
  const m = re.exec(text);
  if (!m) return null;
  return { ms: Math.round(num(m[1]!) * 1000), rest: text.slice(0, m.index) + text.slice(m.index + m[0].length) };
}

/** The time a message points at, in ms: "00:07.5", "giây 7", "giây thứ 7", "at 7 s", "7s". */
export function timeOf(text: string): number | null {
  const clock = /\b(\d{1,2}):(\d{2})(?:[.,](\d))?\b/u.exec(text);
  if (clock) return (Number(clock[1]) * 60 + Number(clock[2])) * 1000 + Number(clock[3] ?? 0) * 100;
  const vi = /giây(?:\s+thứ)?\s+(\d{1,3}(?:[.,]\d)?)/iu.exec(text);
  if (vi) return Math.round(num(vi[1]!) * 1000);
  const en = /(?:^|[^\w.,])(\d{1,3}(?:[.,]\d)?)\s*(?:s|sec|seconds?)\b/iu.exec(text);
  if (en) return Math.round(num(en[1]!) * 1000);
  return null;
}

/** The shot a message names by number ("shot 3", "cảnh 3", "#3"), as its index. */
function shotNumberOf(text: string): number | null {
  const m = /(?:shot|cảnh|clip|#)\s*(?:số\s*)?(\d{1,2})\b/iu.exec(text);
  return m ? Number(m[1]) - 1 : null;
}

const has = (t: string, words: string[]) => words.some((w) => t.includes(w));

const BUILD = ["dựng từ storyboard", "dựng video", "dựng bản", "cắt bản", "build the cut", "build from storyboard", "assemble"];
const ADD = ["thêm shot", "thêm cảnh", "shot mới", "cảnh mới", "add a shot", "add shot", "new shot"];
const VOICE = ["giọng", "lồng tiếng", "đọc lời", "đọc vo", "voice", "voice-over", "voiceover", "narrat", " vo "];
const EXTEND = ["nối dài", "kéo dài", "dài thêm", "dài hơn", "extend", "lengthen", "longer"];
const REPLACE = ["thay", "làm lại", "tạo lại", "đổi", "sửa", "chậm lại", "nhanh lên", "regenerate", "replace", "redo", "remake", "change", "make it"];

/** What `text` asks of the crew, said with the playhead at `playheadMs`. */
export function parseVideoCommand(text: string, t: Timeline, playheadMs: number): VideoCommand {
  const raw = text.replace(/@[\p{L}\p{N}_]+/gu, " ").replace(/\s+/g, " ").trim();
  const low = ` ${fold(raw)} `;
  const placed = layout(t);

  const amount = amountOf(raw);
  const byNumber = shotNumberOf(raw);
  const at = timeOf(amount ? amount.rest : raw);
  const index =
    byNumber !== null && byNumber >= 0 && byNumber < placed.length ? byNumber : at !== null ? shotIndexAt(t, at) : shotIndexAt(t, playheadMs);
  const shot = index >= 0 ? placed[index] : undefined;

  if (has(low, BUILD)) return { op: "build" };
  if (has(low, ADD) || !placed.length) {
    const brief = raw.replace(/^(?:thêm (?:shot|cảnh)|add (?:a )?shot|new shot|shot mới|cảnh mới)\s*[:,-]?\s*/iu, "").trim();
    return { op: "generate", brief: brief || raw };
  }
  if (has(low, VOICE)) return { op: "voice", shotIds: byNumber !== null && shot ? [shot.id] : null };
  if (shot && has(low, EXTEND)) {
    const ms = Math.min(MAX_EXTEND_MS, amount?.ms ?? DEFAULT_SHOT_MS / 2);
    return { op: "extend", shotId: shot.id, ms: Math.max(100, ms) };
  }
  if (shot && has(low, REPLACE)) return { op: "replace", shotId: shot.id, instruction: raw };
  return { op: "pin", atMs: at ?? playheadMs, body: raw };
}
