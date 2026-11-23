import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// contracts/hub-seam.json is the consumer's half of the seam creative-hub-v1: every hub endpoint the app calls by
// name is listed there, and the owner's OpenAPI keeps each one. Set HUB_CONTRACT to the file
// `evo-agents hub contract print` writes to check the second half too.

interface Endpoint {
  method: string;
  path: string;
}
const seam = JSON.parse(readFileSync("contracts/hub-seam.json", "utf8")) as { seam: string; endpoints: Endpoint[] };
const shape = (p: string) => p.replace(/\$\{[^}]*\}/g, "{}").replace(/\{[^}]*\}/g, "{}");

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? sources(p) : /\.tsx?$/.test(f) ? [p] : [];
  });
}

/** The hub paths the code writes out: `/v1/...` in quotes or backticks, the BFF's pass-through path aside. */
function calledPaths(): Set<string> {
  const found = new Set<string>();
  for (const file of sources("src")) {
    for (const m of readFileSync(file, "utf8").matchAll(/["`](\/v1\/[^"`]*)["`]/g)) {
      const path = m[1]!;
      if (path.startsWith("/v1/${segments")) continue;
      found.add(shape(path));
    }
  }
  return found;
}

describe("the seam creative-hub-v1", () => {
  it("lists each endpoint once, under /v1", () => {
    expect(seam.seam).toBe("creative-hub-v1");
    const keys = seam.endpoints.map((e) => `${e.method} ${e.path}`);
    expect(new Set(keys).size).toBe(keys.length);
    for (const e of seam.endpoints) expect(e.path).toMatch(/^\/v1\//);
  });

  it("lists every hub path the app calls", () => {
    const listed = new Set(seam.endpoints.map((e) => shape(e.path)));
    const missing = [...calledPaths()].filter((p) => !listed.has(p));
    expect(missing).toEqual([]);
  });

  it.skipIf(!process.env.HUB_CONTRACT)("is kept by the hub's OpenAPI", () => {
    const paths = (JSON.parse(readFileSync(process.env.HUB_CONTRACT!, "utf8")) as { openapi: { paths: Record<string, object> } }).openapi.paths;
    const missing = seam.endpoints.filter((e) => !(e.method.toLowerCase() in (paths[e.path] ?? {})));
    expect(missing).toEqual([]);
  });
});
