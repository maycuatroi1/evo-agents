// The rule on explanatory copy of eslint/copy.mjs, run by `pnpm lint` after check-structure:
//
// - every message of messages/en.json whose key names a description, subtitle, hint or intro is listed in
//   eslint/copy-baseline.json, under `frozen` or under `carries` with its kind and why; every entry names a message;
// - `frozen` only shrinks: against main, no key is added.
//
// Main is the merge base of HEAD and origin/main (or $STRUCTURE_BASE_REF), as for check-structure. `--base <file>`
// compares against that baseline file instead of git. A main without the baseline file skips the comparison.
// `--freeze` writes the baseline for the messages as they are, keeping `carries`: run it once, when the rule lands.
import { spawnSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import path from "node:path";
import { parseArgs } from "node:util";

import {
  COPY_BASELINE_FILE,
  checkCopy,
  compareCopyBaselines,
  freeze,
  parseCopyBaseline,
  readCopyBaseline,
  readMessages,
} from "../eslint/copy.mjs";
import { webDir } from "../eslint/structure.mjs";

function git(...args) {
  const result = spawnSync("git", args, { cwd: webDir, encoding: "utf8" });
  return result.status === 0 ? result.stdout.trim() : null;
}

function mainBaseline() {
  const ref = process.env.STRUCTURE_BASE_REF || "origin/main";
  const commit = git("rev-parse", "--verify", "--quiet", `${ref}^{commit}`);
  if (!commit) return { missing: `${ref} is not available` };
  const base = git("merge-base", "HEAD", commit) ?? commit;
  const text = git("show", `${base}:./${COPY_BASELINE_FILE}`);
  return { label: `${ref} (${base.slice(0, 10)})`, baseline: text === null ? null : parseCopyBaseline(text) };
}

const { values } = parseArgs({ options: { base: { type: "string" }, freeze: { type: "boolean" } } });
const messages = readMessages();
const head = readCopyBaseline();

if (values.freeze) {
  const data = {
    $comment:
      "Explanatory copy of messages/en.json (eslint/copy.mjs). frozen: the copy there when the rule landed, a list " +
      "that may only shrink. carries: copy that holds a constraint, a consequence or a security fact (web/DESIGN.md).",
    frozen: freeze(messages, head.carries),
    carries: head.carries,
  };
  writeFileSync(path.join(webDir, COPY_BASELINE_FILE), `${JSON.stringify(data, null, 2)}\n`);
  process.stdout.write(`check-copy: froze ${data.frozen.length} messages.\n`);
  process.exit(0);
}

const problems = checkCopy(messages, head);
const main = values.base
  ? { label: values.base, baseline: readCopyBaseline(path.resolve(values.base)) }
  : mainBaseline();
if (main.missing) {
  process.stderr.write(`check-copy: ${main.missing}; skipped the comparison of the baseline with main.\n`);
} else if (main.baseline) {
  problems.push(...compareCopyBaselines(main.baseline, head).map((problem) => `${COPY_BASELINE_FILE}: ${problem}`));
}

if (problems.length > 0) {
  for (const problem of problems) process.stderr.write(`${problem}\n`);
  process.exit(1);
}

const against = main.missing
  ? "not compared with main"
  : main.baseline
    ? `nothing added against ${main.label}`
    : `no baseline on ${main.label} yet`;
process.stdout.write(
  `check-copy: ${head.frozen.length} frozen and ${Object.keys(head.carries).length} kept messages of copy, ${against}.\n`,
);
