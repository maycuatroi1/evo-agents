import { readdir, readFile } from "node:fs/promises";
import path from "node:path";
import { z } from "zod";
import {
  BrandSchema,
  CostsSchema,
  PopPromptSchema,
  PresetManifestSchema,
  PresetReviewSchema,
  TeamSchema,
  type Preset,
} from "./schema";
import { CrewPresetSchema } from "../crew/roles";
import { patchOf, type ReviewConfigPatch } from "../review/config";

// A preset is a directory of data, the only place a customer's brands, banned terms, teams and P.O.P prompts live:
//   preset.json          manifest: id, name, version
//   brands/*.json        one brand space each: five knowledge layers and its banned terms
//   teams.json           the specialist teams
//   pop-prompts/*.json   arrays of versioned P.O.P prompts
//   costs.json           optional: what an outside agency charges per deliverable format
//   crew.json            optional: the agents of each brand space's crew (src/lib/crew/roles.ts)
//   review.json          optional: the sign-off chain and the gates each brand space starts with (src/lib/review/config.ts)

async function readJson<T>(file: string, schema: z.ZodType<T>): Promise<T> {
  const raw = await readFile(file, "utf8");
  const parsed = schema.safeParse(JSON.parse(raw));
  if (!parsed.success) {
    throw new Error(`${file}: ${parsed.error.issues.map((i) => `${i.path.join(".")} ${i.message}`).join("; ")}`);
  }
  return parsed.data;
}

async function jsonFiles(dir: string): Promise<string[]> {
  const names = await readdir(dir).catch((e: NodeJS.ErrnoException) => (e.code === "ENOENT" ? [] : Promise.reject(e)));
  return names.filter((n) => n.endsWith(".json")).sort().map((n) => path.join(dir, n));
}

export async function loadPreset(dir: string): Promise<Preset> {
  const manifest = await readJson(path.join(dir, "preset.json"), PresetManifestSchema);
  const brands = await Promise.all((await jsonFiles(path.join(dir, "brands"))).map((f) => readJson(f, BrandSchema)));
  if (brands.length === 0) throw new Error(`${dir}: a preset needs at least one brand`);
  const teams = await readJson(path.join(dir, "teams.json"), z.array(TeamSchema)).catch((e: NodeJS.ErrnoException) =>
    e.code === "ENOENT" ? [] : Promise.reject(e),
  );
  const batches = await Promise.all(
    (await jsonFiles(path.join(dir, "pop-prompts"))).map((f) => readJson(f, z.array(PopPromptSchema))),
  );
  const prompts = batches.flat();
  const costs = await readJson(path.join(dir, "costs.json"), CostsSchema).catch((e: NodeJS.ErrnoException) =>
    e.code === "ENOENT" ? null : Promise.reject(e),
  );

  const crew = await readJson(path.join(dir, "crew.json"), CrewPresetSchema).catch((e: NodeJS.ErrnoException) =>
    e.code === "ENOENT" ? null : Promise.reject(e),
  );

  const reviewFile = await readJson(path.join(dir, "review.json"), PresetReviewSchema).catch((e: NodeJS.ErrnoException) =>
    e.code === "ENOENT" ? null : Promise.reject(e),
  );

  const slugs = new Set(brands.map((b) => b.slug));
  if (slugs.size !== brands.length) throw new Error(`${dir}: two brands share a slug`);
  for (const b of Object.keys(reviewFile?.brands ?? {})) if (!slugs.has(b)) throw new Error(`${dir}: review.json names an unknown brand ${b}`);
  const review: Record<string, ReviewConfigPatch> = {};
  if (reviewFile) {
    const all = patchOf({ chain: reviewFile.chain, gates: reviewFile.gates });
    for (const b of brands) {
      const own = { ...all, ...patchOf(reviewFile.brands?.[b.slug]) };
      if (own.chain || own.gates) review[b.slug] = own;
    }
  }
  for (const b of Object.keys(crew?.brands ?? {})) if (!slugs.has(b)) throw new Error(`${dir}: crew.json names an unknown brand ${b}`);
  const teamSlugs = new Set(teams.map((t) => t.slug));
  const seen = new Set<string>();
  for (const p of prompts) {
    if (p.brand && !slugs.has(p.brand)) throw new Error(`${dir}: prompt ${p.slug} names an unknown brand ${p.brand}`);
    if (p.team && !teamSlugs.has(p.team)) throw new Error(`${dir}: prompt ${p.slug} names an unknown team ${p.team}`);
    const key = `${p.brand ?? "*"}/${p.slug}/${p.version}`;
    if (seen.has(key)) throw new Error(`${dir}: prompt ${key} appears twice`);
    seen.add(key);
  }
  for (const b of brands) {
    const codes = new Set(b.standards.map((s) => s.code));
    if (codes.size !== b.standards.length) throw new Error(`${dir}: brand ${b.slug} repeats a standard code`);
  }
  return { manifest, brands, teams, prompts, costs, crew, review };
}
