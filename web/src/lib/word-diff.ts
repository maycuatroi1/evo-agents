import { type DiffKind, type DiffLine, editScript, MAX_CELLS, MAX_STEPS, toIds } from "./line-diff";

export type WordPart = { kind: DiffKind; text: string };

export const WORD_BUDGET = 4 * MAX_CELLS;
export const WORD_STEPS = 4 * MAX_STEPS;

export const MIN_SHARED = 0.3;

const TOKEN = /[\p{L}\p{M}\p{N}]+|\s+|[^\p{L}\p{M}\p{N}\s]\p{M}*/gu;

export type Budget = { left: number; steps: number };

export function newBudget(cells: number = WORD_BUDGET, steps: number = WORD_STEPS): Budget {
  return { left: cells, steps };
}

export function tokenize(text: string): string[] {
  return text.match(TOKEN) ?? [];
}

const blank = (text: string) => text.trim() === "";

export function diffWords(before: string, after: string, budget: Budget = newBudget()): WordPart[] | null {
  const a = tokenize(before);
  const b = tokenize(after);
  let head = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head++;
  let tail = 0;
  while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;

  const [ai, bi] = toIds(a.slice(head, a.length - tail), b.slice(head, b.length - tail));
  const middle = editScript(ai, bi, Math.min(MAX_CELLS, budget.left), budget, Math.min(MAX_STEPS, budget.steps));
  if (middle === null) return null;
  const script: DiffKind[] = [...new Array<DiffKind>(head).fill("same"), ...middle, ...new Array<DiffKind>(tail).fill("same")];

  // Runs of the script: an unchanged run of words, or a changed run with its removed and added text.
  type Run = { same: string } | { del: string; add: string };
  const runs: Run[] = [];
  let i = 0;
  let j = 0;
  for (let k = 0; k < script.length; ) {
    if (script[k] === "same") {
      let text = "";
      while (k < script.length && script[k] === "same") {
        text += a[i++];
        j++;
        k++;
      }
      runs.push({ same: text });
      continue;
    }
    let del = "";
    let add = "";
    while (k < script.length && script[k] !== "same") {
      if (script[k] === "del") del += a[i++];
      else add += b[j++];
      k++;
    }
    runs.push({ del, add });
  }

  // A run of white space alone between two changed runs joins them.
  const joined: Run[] = [];
  for (let k = 0; k < runs.length; k++) {
    const run = runs[k];
    const prev = joined[joined.length - 1];
    const next = runs[k + 1];
    if ("same" in run && blank(run.same) && prev && !("same" in prev) && next && !("same" in next)) {
      prev.del += run.same + next.del;
      prev.add += run.same + next.add;
      k++;
      continue;
    }
    if (!("same" in run) && prev && !("same" in prev)) {
      prev.del += run.del;
      prev.add += run.add;
      continue;
    }
    joined.push("same" in run ? run : { ...run });
  }

  const parts: WordPart[] = [];
  for (const run of joined) {
    if ("same" in run) parts.push({ kind: "same", text: run.same });
    else {
      if (run.del) parts.push({ kind: "del", text: run.del });
      if (run.add) parts.push({ kind: "add", text: run.add });
    }
  }
  return parts;
}

export function sharedShare(parts: readonly WordPart[]): number {
  let same = 0;
  let total = 0;
  for (const part of parts) {
    if (part.kind === "same") {
      same += 2 * part.text.length;
      total += 2 * part.text.length;
    } else total += part.text.length;
  }
  return total === 0 ? 1 : same / total;
}

export function lineWords(lines: readonly DiffLine[], budget: Budget = newBudget()): (WordPart[] | null)[] {
  const out = new Array<WordPart[] | null>(lines.length).fill(null);
  let k = 0;
  while (k < lines.length) {
    if (lines[k].kind === "same") {
      k++;
      continue;
    }
    const dels: number[] = [];
    const adds: number[] = [];
    while (k < lines.length && lines[k].kind !== "same") {
      (lines[k].kind === "del" ? dels : adds).push(k);
      k++;
    }
    for (let p = 0; p < Math.min(dels.length, adds.length); p++) {
      const parts = diffWords(lines[dels[p]].text, lines[adds[p]].text, budget);
      if (!parts || sharedShare(parts) < MIN_SHARED) continue;
      out[dels[p]] = parts.filter((part) => part.kind !== "add");
      out[adds[p]] = parts.filter((part) => part.kind !== "del");
    }
  }
  return out;
}
