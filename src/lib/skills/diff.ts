import type { SkillFile } from "./format";

// The diff a writer reviews before an upstream update goes live: per file, added, removed or changed, and for a
// changed text file its lines with three of context around each change.

export interface DiffLine {
  op: " " | "+" | "-";
  text: string;
}

export interface FileDiff {
  path: string;
  change: "added" | "removed" | "changed";
  lines: DiffLine[];
  added: number;
  removed: number;
}

const CONTEXT = 3;
const MAX_CELLS = 4_000_000;

/** The lines of `a` turned into `b`: a longest common subsequence, or the whole of each when they are too long. */
export function lineDiff(a: string[], b: string[]): DiffLine[] {
  if (a.length * b.length > MAX_CELLS) return [...a.map((text) => ({ op: "-" as const, text })), ...b.map((text) => ({ op: "+" as const, text }))];
  const n = a.length;
  const m = b.length;
  const lcs: Uint32Array[] = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) lcs[i]![j] = a[i] === b[j] ? lcs[i + 1]![j + 1]! + 1 : Math.max(lcs[i + 1]![j]!, lcs[i]![j + 1]!);
  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      out.push({ op: " ", text: a[i]! });
      i++;
      j++;
    } else if (lcs[i + 1]![j]! >= lcs[i]![j + 1]!) out.push({ op: "-", text: a[i++]! });
    else out.push({ op: "+", text: b[j++]! });
  }
  while (i < n) out.push({ op: "-", text: a[i++]! });
  while (j < m) out.push({ op: "+", text: b[j++]! });
  return out;
}

/** The changed lines with CONTEXT lines around them; a gap is one "..." line. */
export function hunks(lines: DiffLine[]): DiffLine[] {
  const keep = new Array<boolean>(lines.length).fill(false);
  lines.forEach((l, k) => {
    if (l.op === " ") return;
    for (let x = Math.max(0, k - CONTEXT); x <= Math.min(lines.length - 1, k + CONTEXT); x++) keep[x] = true;
  });
  const out: DiffLine[] = [];
  let gap = false;
  lines.forEach((l, k) => {
    if (keep[k]) {
      out.push(l);
      gap = false;
    } else if (!gap) {
      out.push({ op: " ", text: "..." });
      gap = true;
    }
  });
  return out;
}

const textOf = (f: SkillFile) => (f.encoding === "utf8" ? f.content.split("\n") : [`(binary, ${Math.round((f.content.length * 3) / 4)} bytes)`]);

/** What changed from the files of one version to another's. */
export function diffFiles(before: SkillFile[], after: SkillFile[]): FileDiff[] {
  const paths = [...new Set([...before.map((f) => f.path), ...after.map((f) => f.path)])].sort();
  const out: FileDiff[] = [];
  for (const path of paths) {
    const a = before.find((f) => f.path === path);
    const b = after.find((f) => f.path === path);
    if (a && b && a.encoding === b.encoding && a.content === b.content) continue;
    const lines = lineDiff(a ? textOf(a) : [], b ? textOf(b) : []);
    out.push({
      path,
      change: !a ? "added" : !b ? "removed" : "changed",
      lines: hunks(lines),
      added: lines.filter((l) => l.op === "+").length,
      removed: lines.filter((l) => l.op === "-").length,
    });
  }
  return out;
}
