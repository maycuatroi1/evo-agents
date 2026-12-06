// Removes what the comment rules of AGENTS.md always remove from web sources: JSDoc and block comments, runs of two
// or more `//` lines, and every comment of a test. Lone one-line comments are left for a reader to judge. Rerunning
// it changes nothing.
// Usage: node scripts/strip-comments.mjs [--check] PATH...
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { parseArgs } from "node:util";

import { sourceFiles, strip } from "../eslint/comments.mjs";
import { webDir } from "../eslint/structure.mjs";

const { values, positionals } = parseArgs({ allowPositionals: true, options: { check: { type: "boolean" } } });
const prefixes = positionals.map((item) => path.relative(webDir, path.resolve(item)).replace(/\/$/, ""));
let changed = 0;
for (const file of sourceFiles(webDir)) {
  if (!prefixes.some((prefix) => prefix === "" || file === prefix || file.startsWith(`${prefix}/`))) continue;
  if (file === "scripts/strip-comments.mjs") continue;
  const full = path.join(webDir, file);
  const before = readFileSync(full, "utf8");
  const { text } = strip(before, file);
  if (text === before) continue;
  changed += 1;
  if (values.check) process.stdout.write(`${file}\n`);
  else writeFileSync(full, text);
}
process.stdout.write(`strip-comments: ${changed} files ${values.check ? "would change" : "changed"}\n`);
if (values.check && changed) process.exit(1);
