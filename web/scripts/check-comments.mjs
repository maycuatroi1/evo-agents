import { spawnSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import path from "node:path";
import { parseArgs } from "node:util";

import {
  checkComments,
  COMMENTS_BASELINE_FILE,
  compareCommentsBaselines,
  countFiles,
  formatCommentsBaseline,
  parseCommentsBaseline,
  readCommentsBaseline,
} from "../eslint/comments.mjs";
import { webDir } from "../eslint/structure.mjs";

function git(...args) {
  const result = spawnSync("git", args, { cwd: webDir, encoding: "utf8" });
  return result.status === 0 ? result.stdout.trim() : null;
}

function mainBaseline() {
  const ref = process.env.STRUCTURE_BASE_REF || "origin/main";
  const commitOf = () => git("rev-parse", "--verify", "--quiet", `${ref}^{commit}`);
  let commit = commitOf();
  if (!commit && process.env.CI && ref === "origin/main") {
    git("fetch", "--quiet", "--no-tags", "--depth=1", "origin", "+refs/heads/main:refs/remotes/origin/main");
    commit = commitOf();
  }
  if (!commit) return { missing: `${ref} is not available` };
  const base = git("merge-base", "HEAD", commit) ?? commit;
  const text = git("show", `${base}:./${COMMENTS_BASELINE_FILE}`);
  return { label: `${ref} (${base.slice(0, 10)})`, baseline: text === null ? null : parseCommentsBaseline(text) };
}

function run() {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: { report: { type: "boolean" }, json: { type: "boolean" }, tighten: { type: "boolean" } },
  });

  if (values.report) {
    const counts = countFiles(webDir, positionals);
    const total = Object.values(counts).reduce((sum, lines) => sum + lines, 0);
    if (values.json) {
      process.stdout.write(`${JSON.stringify({ comment_lines: total, files: counts }, null, 2)}\n`);
    } else {
      const top = Object.entries(counts)
        .filter(([, lines]) => lines > 0)
        .sort(([, a], [, b]) => b - a);
      for (const [file, lines] of top) process.stdout.write(`${String(lines).padStart(5)} ${file}\n`);
      process.stdout.write(`${total} comment lines in ${Object.keys(counts).length} files\n`);
    }
    return 0;
  }

  const counts = countFiles(webDir);
  const head = readCommentsBaseline();

  if (values.tighten) {
    const lowered = Object.fromEntries(
      Object.entries(head)
        .filter(([file]) => file in counts)
        .map(([file, lines]) => [file, Math.min(lines, counts[file])]),
    );
    writeFileSync(path.join(webDir, COMMENTS_BASELINE_FILE), formatCommentsBaseline(lowered));
    process.stdout.write(`check-comments: wrote ${COMMENTS_BASELINE_FILE}.\n`);
    return 0;
  }

  const problems = checkComments(counts, head).map((problem) => `${COMMENTS_BASELINE_FILE}: ${problem}`);
  const main = mainBaseline();
  if (main.missing) {
    if (process.env.CI) problems.push(`${COMMENTS_BASELINE_FILE}: cannot compare with main: ${main.missing}.`);
    else process.stderr.write(`check-comments: ${main.missing}; skipped the comparison of the baseline with main.\n`);
  } else if (main.baseline) {
    problems.push(
      ...compareCommentsBaselines(main.baseline, head).map((problem) => `${COMMENTS_BASELINE_FILE}: ${problem}`),
    );
  }

  if (problems.length > 0) {
    for (const problem of problems) process.stderr.write(`${problem}\n`);
    return 1;
  }

  const total = Object.values(counts).reduce((sum, lines) => sum + lines, 0);
  process.stdout.write(
    `check-comments: ${Object.keys(counts).length} files within budget, ${total} comment lines; ` +
      `${main.baseline ? `nothing added or raised against ${main.label}` : "no baseline on main yet"}.\n`,
  );
  return 0;
}

process.exitCode = run();
