import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const COPY_BASELINE_FILE = "eslint/copy-baseline.json";
export const MESSAGES_FILE = "messages/en.json";
export const CARRIES = ["constraint", "consequence", "security"];
const COPY_WORDS = new Set([
  "description",
  "descriptions",
  "subtitle",
  "hint",
  "hints",
  "intro",
  "lead",
  "help",
  "blurb",
  "explain",
  "explainer",
  "tagline",
]);

const webDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

export function isCopyKey(key) {
  const words = key
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .toLowerCase()
    .split(/[\s_-]+/);
  return words.some((word) => COPY_WORDS.has(word));
}

export function copyKeys(messages, prefix = "") {
  const found = [];
  for (const [key, value] of Object.entries(messages)) {
    const full = prefix ? `${prefix}.${key}` : key;
    if (value !== null && typeof value === "object") found.push(...copyKeys(value, full));
    else if (typeof value === "string" && isCopyKey(key)) found.push(full);
  }
  return found.sort();
}

export function parseCopyBaseline(text) {
  const raw = JSON.parse(text);
  return { frozen: raw.frozen ?? [], carries: raw.carries ?? {} };
}

export function readCopyBaseline(file = path.join(webDir, COPY_BASELINE_FILE)) {
  try {
    return parseCopyBaseline(readFileSync(file, "utf8"));
  } catch (error) {
    if (error.code === "ENOENT") return { frozen: [], carries: {} };
    throw error;
  }
}

export function readMessages(file = path.join(webDir, MESSAGES_FILE)) {
  return JSON.parse(readFileSync(file, "utf8"));
}

export function checkCopy(messages, baseline) {
  const problems = [];
  const keys = copyKeys(messages);
  const present = new Set(keys);
  const frozen = new Set(baseline.frozen);
  for (const key of keys) {
    if (frozen.has(key) || key in baseline.carries) continue;
    problems.push(
      `${MESSAGES_FILE}: ${key} is explanatory copy (DESIGN.md: no subtitle, description, hint or intro that restates ` +
        "the title, the label or what the control does). Remove it, or, when it carries a constraint, a consequence or " +
        `a security fact, list it under "carries" in ${COPY_BASELINE_FILE} with that kind and why.`,
    );
  }
  for (const key of new Set([...baseline.frozen, ...Object.keys(baseline.carries)])) {
    if (!present.has(key)) {
      problems.push(`${COPY_BASELINE_FILE}: ${key} names no copy of ${MESSAGES_FILE} any more; remove the entry.`);
    }
  }
  for (const [key, entry] of Object.entries(baseline.carries)) {
    if (!CARRIES.includes(entry?.kind) || typeof entry?.why !== "string" || !entry.why.trim()) {
      problems.push(
        `${COPY_BASELINE_FILE}: carries.${key} needs a kind (${CARRIES.join(", ")}) and a why that names the fact.`,
      );
    }
  }
  return problems;
}

export function compareCopyBaselines(base, head) {
  const before = new Set(base.frozen);
  return head.frozen
    .filter((key) => !before.has(key))
    .map(
      (key) =>
        `frozen: ${key} is not in the baseline on main. Do not add copy to "frozen", a list that may only shrink: ` +
        "remove the copy, or list it under carries with the constraint, consequence or security fact it holds.",
    );
}

export function freeze(messages, carries = {}) {
  return copyKeys(messages).filter((key) => !(key in carries));
}
