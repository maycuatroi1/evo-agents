import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";

import ts from "typescript";

import { webDir } from "./structure.mjs";

export const COMMENTS_BASELINE_FILE = "eslint/comments-baseline.json";
export const FLOOR = 2;
const SOURCE = /\.(ts|tsx|mts|cts|js|jsx|mjs|cjs)$/;
const GENERATED = new Set(["src/lib/api/schema.d.ts", "next-env.d.ts"]);
const DIRECTIVE =
  /^(\/\/\/\s*<reference|\/[/*]\**\s*(eslint-|eslint\s|global\s|@ts-|prettier-ignore|istanbul\s|c8\s|v8\s|webpack|@vite-ignore|[#@]__PURE__|biome-ignore|@vitest-environment|@jest-environment))/;

export const isDirective = (comment) => DIRECTIVE.test(comment.trim());

function scriptKind(file) {
  if (/\.(tsx|jsx)$/.test(file)) return ts.ScriptKind.TSX;
  if (/\.(js|mjs|cjs)$/.test(file)) return ts.ScriptKind.JS;
  return ts.ScriptKind.TS;
}

export function comments(text, file = "file.ts") {
  const source = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, false, scriptKind(file));
  const found = new Map();
  const jsxText = [];
  const add = (ranges) => {
    for (const range of ranges ?? []) {
      if (found.has(range.pos)) continue;
      const body = text.slice(range.pos, range.end);
      found.set(range.pos, { pos: range.pos, end: range.end, text: body, directive: isDirective(body) });
    }
  };
  const visit = (node) => {
    if (node.kind === ts.SyntaxKind.JsxText) {
      jsxText.push([node.pos, node.end]);
      return;
    }
    add(ts.getLeadingCommentRanges(text, node.pos));
    add(ts.getTrailingCommentRanges(text, node.end));
    node.getChildren(source).forEach(visit);
  };
  add(ts.getLeadingCommentRanges(text, 0));
  visit(source);
  return [...found.values()]
    .filter((comment) => !jsxText.some(([pos, end]) => comment.pos >= pos && comment.pos < end))
    .sort((a, b) => a.pos - b.pos);
}

export function commentLines(text, file) {
  const starts = [0];
  for (let i = 0; i < text.length; i += 1) if (text[i] === "\n") starts.push(i + 1);
  const lineOf = (offset) => {
    let low = 0;
    let high = starts.length - 1;
    while (low < high) {
      const mid = (low + high + 1) >> 1;
      if (starts[mid] <= offset) low = mid;
      else high = mid - 1;
    }
    return low;
  };
  const lines = new Set();
  for (const comment of comments(text, file)) {
    if (comment.directive) continue;
    for (let line = lineOf(comment.pos); line <= lineOf(comment.end - 1); line += 1) lines.add(line);
  }
  return lines.size;
}

export function sourceFiles(root = webDir) {
  const result = spawnSync("git", ["ls-files", "--cached", "--others", "--exclude-standard", "-z"], {
    cwd: root,
    encoding: "utf8",
  });
  if (result.status !== 0) throw new Error(`git ls-files failed in ${root}: ${result.stderr}`);
  return result.stdout
    .split("\0")
    .filter((file) => SOURCE.test(file) && !GENERATED.has(file) && !file.split("/").includes("node_modules"))
    .filter((file) => {
      try {
        readFileSync(path.join(root, file));
        return true;
      } catch {
        return false;
      }
    })
    .sort();
}

export function countFiles(root = webDir, paths = []) {
  const prefixes = paths.map((item) => item.replace(/\/$/, ""));
  const counts = {};
  for (const file of sourceFiles(root)) {
    if (prefixes.length && !prefixes.some((prefix) => file === prefix || file.startsWith(`${prefix}/`))) continue;
    counts[file] = commentLines(readFileSync(path.join(root, file), "utf8"), file);
  }
  return counts;
}

export function parseCommentsBaseline(text) {
  return JSON.parse(text).files ?? {};
}

export function readCommentsBaseline(file = path.join(webDir, COMMENTS_BASELINE_FILE)) {
  try {
    return parseCommentsBaseline(readFileSync(file, "utf8"));
  } catch (error) {
    if (error.code === "ENOENT") return {};
    throw error;
  }
}

export function formatCommentsBaseline(counts) {
  const files = Object.fromEntries(
    Object.entries(counts)
      .filter(([, lines]) => lines > FLOOR)
      .sort(([a], [b]) => (a < b ? -1 : 1)),
  );
  return `${JSON.stringify({ files }, null, 2)}\n`;
}

export function checkComments(counts, baseline) {
  const problems = [];
  for (const [file, lines] of Object.entries(counts)) {
    const budget = Math.max(baseline[file] ?? 0, FLOOR);
    if (lines > budget) {
      problems.push(
        `${file}: ${lines} comment lines, over its budget of ${budget}. Keep only one-line comments that say why ` +
          "the code cannot say it (AGENTS.md, Comments and docstrings); never raise the baseline.",
      );
    }
  }
  for (const [file, lines] of Object.entries(baseline)) {
    if (!(file in counts)) problems.push(`${file}: in the baseline but not a counted file. Run --tighten.`);
    else if (counts[file] < lines) {
      problems.push(`${file}: the baseline allows ${lines} comment lines, the code has ${counts[file]}. Run --tighten.`);
    }
  }
  return problems;
}

export function compareCommentsBaselines(base, head) {
  const problems = [];
  for (const [file, lines] of Object.entries(head)) {
    const before = base[file];
    if (before === undefined) problems.push(`${file} (${lines}) is not in the baseline on main.`);
    else if (lines > before) problems.push(`${file} is frozen at ${before} on main, not ${lines}.`);
  }
  return problems;
}

const TEST = /^(e2e\/|src\/test\/)|\.test\.(ts|tsx|mjs|js)$/;
const TOOL_READ = /@(type|typedef|satisfies|template|import|callback|param\s*\{|returns?\s*\{|deprecated|jsx)/;

const lineStart = (text, offset) => text.lastIndexOf("\n", offset - 1) + 1;
const lineEnd = (text, offset) => {
  const end = text.indexOf("\n", offset);
  return end === -1 ? text.length : end;
};
const standalone = (text, comment) =>
  !text.slice(lineStart(text, comment.pos), comment.pos).trim() &&
  !text.slice(comment.end, lineEnd(text, comment.end)).trim();

function removable(text, list, test) {
  const lineRun = new Set();
  for (let i = 0; i < list.length; i += 1) {
    const [a, b] = [list[i], list[i + 1]];
    if (!b || !a.text.startsWith("//") || !b.text.startsWith("//")) continue;
    if (!standalone(text, a) || !standalone(text, b)) continue;
    if (text.slice(a.end, b.pos).split("\n").length === 2) {
      lineRun.add(a.pos);
      lineRun.add(b.pos);
    }
  }
  return list.filter((comment) => {
    if (comment.directive || TOOL_READ.test(comment.text)) return false;
    if (test || !comment.text.startsWith("//")) return true;
    return lineRun.has(comment.pos);
  });
}

export function strip(text, file) {
  const list = comments(text, file);
  const gone = removable(text, list, TEST.test(file));
  let out = text;
  for (const comment of [...gone].reverse()) {
    let { pos, end } = comment;
    const before = out.slice(lineStart(out, pos), pos);
    const after = out.slice(end, lineEnd(out, end));
    if (/\{\s*$/.test(before) && /^\s*\}/.test(after)) {
      pos = out.lastIndexOf("{", pos);
      end = out.indexOf("}", end) + 1;
    }
    const start = lineStart(out, pos);
    const stop = lineEnd(out, end);
    if (!out.slice(start, pos).trim() && !out.slice(end, stop).trim()) {
      let cut = Math.min(stop + 1, out.length);
      const prevBlank = start >= 1 && out.slice(lineStart(out, start - 1), start - 1).trim() === "";
      const nextBlank = out.slice(cut, lineEnd(out, cut)).trim() === "" && cut < out.length;
      const atBlockStart = /[{([]\s*$/.test(out.slice(0, start).trimEnd().slice(-1));
      if (nextBlank && (prevBlank || atBlockStart || start === 0)) cut = Math.min(lineEnd(out, cut) + 1, out.length);
      out = out.slice(0, start) + out.slice(cut);
    } else if (!out.slice(end, stop).trim()) {
      out = out.slice(0, pos).trimEnd() + out.slice(stop);
    } else {
      out = out.slice(0, pos) + out.slice(end).replace(/^[ \t]+/, out.slice(0, pos).endsWith(" ") ? "" : " ");
    }
  }
  return { text: out, removed: gone.length };
}
