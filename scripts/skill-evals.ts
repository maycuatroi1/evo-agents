import { writeFile } from "node:fs/promises";
import path from "node:path";
import { loadPreset } from "../src/lib/presets/loader";
import { review } from "../src/lib/skills/compliance";
import { readEvals, readManifest } from "../src/lib/skills/format";

// Offline static scores per skill; the hub's own evals run when a space installs it.
const name = process.argv.slice(2).find((a) => !a.startsWith("--"));
if (!name) {
  console.error("usage: pnpm skill:evals <preset directory name under presets/> [--write]");
  process.exit(2);
}
const dir = path.resolve("presets", name);
const preset = await loadPreset(dir);
if (!preset.skills) throw new Error(`${dir} has no skills/`);
const brand = preset.brands[0]!;
const ctx = {
  space: brand.name,
  brainDoc: `brand-brain-${brand.slug}`,
  banned: brand.bannedTerms,
  layers: brand.layers,
  locks: [],
};
const VIETNAMESE = /[ăâđêôơưáàảãạấầẩẫậắằẳẵặéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ]/i;
const scores: Record<string, number> = {};
for (const item of preset.skills.items) {
  const { manifest, problems } = readManifest(item.files);
  const skillMd = item.files.find((f) => f.path === "SKILL.md")?.content ?? "";
  const result = review(item.files, ctx);
  const cases = readEvals(item.files).cases;
  const checks: boolean[] = [
    problems.length === 0,
    manifest.name === item.name,
    VIETNAMESE.test(manifest.description),
    !result.blocked,
    !result.findings.some((f) => f.kind === "changed"),
    skillMd.includes("## Quy định quảng cáo ngân hàng"),
    !brand.bannedTerms.some((b) => skillMd.toLowerCase().includes(b.term.toLowerCase())),
    /MIT License/.test(item.files.find((f) => f.path === "LICENSE")?.content ?? ""),
    cases.length >= 2,
    ...cases.flatMap((c) => [c.expected.length > 0, c.expectations.length >= 2, VIETNAMESE.test(c.prompt)]),
  ];
  scores[item.name] = Math.round((checks.filter(Boolean).length / checks.length) * 100) / 100;
}
const low = Object.entries(scores).filter(([, v]) => v < 0.8);
console.log(`${Object.keys(scores).length} skills, lowest ${Math.min(...Object.values(scores))}${low.length ? `, under 0.8: ${low.map(([k]) => k).join(", ")}` : ""}`);
if (process.argv.includes("--write")) await writeFile(path.join(dir, "skills/evals.json"), `${JSON.stringify(scores, null, 2)}\n`);
process.exit(low.length ? 1 : 0);
