import { z } from "zod";
import { fold, type BannedTerm } from "../brain/check";
import { answerWith, type AnsweredBy, type ModelAsk } from "../model/answer";
import { MIN_REPEAT, clusterSignals, type Pattern, type Signal } from "./loop";

// The Curator's step 2 answered by the model: the Curator's task run of the space's hub project reads the notes of the
// capture (review pins, return reasons, thread messages, run findings) and the brain's banned terms, and groups the
// notes that say the same thing. The answer is checked before the cycle keeps it: the schema, every note id one of the
// capture's, a group of at least MIN_REPEAT notes, a "banned" group naming a term the brain has. clusterSignals, the
// rule reader, groups them when the model cannot.

const MAX_TASK_SIGNALS = 200;
const NOTE_CHARS = 600;

const ModelPattern = z.object({
  kind: z.enum(["phrase", "banned", "topic"]),
  label: z.string().trim().min(2).max(120),
  signal_ids: z.array(z.string().min(1).max(100)).min(1).max(MAX_TASK_SIGNALS),
});

const ModelGroups = z.object({ patterns: z.array(ModelPattern).max(30) });

/** The task the Curator's run gets: the notes, the banned terms and the answer's shape. */
export function curatorTask(signals: Signal[], banned: BannedTerm[], minRepeat = MIN_REPEAT): string {
  const notes = signals
    .slice(0, MAX_TASK_SIGNALS)
    .map((s) => `- ${s.id} [${s.source}${s.agent ? `, ${s.agent}` : ""}] ${s.text.replace(/\s+/g, " ").slice(0, NOTE_CHARS)}`)
    .join("\n");
  return [
    "You are the Curator of a brand's creative crew. Group the review notes below that ask for the same fix.",
    `Keep only groups of at least ${minRepeat} notes. A group is "banned" when its notes name one of the brand's banned terms`,
    '(label: that term), "phrase" when they return the same wording that should become a banned term (label: the phrase,',
    'lower case, as written), and "topic" otherwise (label: a few words naming the problem). A note may sit in several groups.',
    "",
    `Banned terms: ${banned.map((b) => `"${b.term}"`).join(", ") || "none"}.`,
    "",
    "Notes (id [source, agent] text):",
    notes || "(none)",
    "",
    'Answer with one JSON object only: {"patterns": [{"kind": "phrase|banned|topic", "label": "...", "signal_ids": ["<note id>", ...]}]},',
    'the largest group first; {"patterns": []} when nothing repeats.',
  ].join("\n");
}

/** The model's groups as the cycle's patterns, or null when they do not hold. */
export function checkGroups(json: unknown, signals: Signal[], banned: BannedTerm[], minRepeat = MIN_REPEAT): Pattern[] | null {
  const parsed = ModelGroups.safeParse(json);
  if (!parsed.success) return null;
  const known = new Set(signals.map((s) => s.id));
  const groups = new Map<string, Pattern>();
  for (const p of parsed.data.patterns) {
    if (p.signal_ids.some((id) => !known.has(id))) return null;
    let label = p.label;
    if (p.kind === "banned") {
      const term = banned.find((b) => fold(b.term) === fold(p.label));
      if (!term) return null;
      label = term.term;
    } else if (p.kind === "phrase") {
      label = fold(p.label).slice(0, 60);
    }
    const key = `${p.kind}:${fold(label)}`;
    const g = groups.get(key) ?? { key, kind: p.kind, label, count: 0, signalIds: [] };
    for (const id of p.signal_ids) {
      if (g.signalIds.includes(id)) continue;
      g.signalIds.push(id);
      g.count += 1;
    }
    groups.set(key, g);
  }
  return [...groups.values()].filter((g) => g.count >= minRepeat).sort((a, b) => b.count - a.count || a.key.localeCompare(b.key));
}

export type CuratorAsk = Omit<ModelAsk<Pattern[]>, "task" | "check" | "who" | "title">;

/** Step 2's groups: the model's when the space has a hub project and its answer holds, clusterSignals' otherwise, and
 * who grouped them. */
export async function groupSignals(signals: Signal[], banned: BannedTerm[], ask: CuratorAsk): Promise<{ patterns: Pattern[]; by: AnsweredBy }> {
  const { value, by } = await answerWith<Pattern[]>(
    {
      ...ask,
      who: "curator",
      title: "Curator: group the notes that repeat",
      task: curatorTask(signals, banned),
      input: { surface: "curator", notes: signals.length, ...(ask.input ?? {}) },
      check: (json) => checkGroups(json, signals, banned),
    },
    () => clusterSignals(signals, banned),
  );
  return { patterns: value, by };
}
