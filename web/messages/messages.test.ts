import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import en from "./en.json";
import vi from "./vi.json";

type Tree = { [key: string]: string | Tree };

function leaves(tree: Tree, prefix = ""): Map<string, string> {
  const found = new Map<string, string>();
  for (const [key, value] of Object.entries(tree)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (typeof value === "string") found.set(path, value);
    else for (const [inner, text] of leaves(value, path)) found.set(inner, text);
  }
  return found;
}

const CLI = /evo-agents (?:hub|worker)\b|<command>/;
const MACHINE_KEYS = ["login.", "invite.", "workers.", "admin.revokeToken.", "plugins.admin.publishCommand", "market.seller.", "projectSettings.setup."];
const MACHINE_FILES = ["workers/", "invites/commands.ts", "product/commands.ts", "runs/run-actions.tsx", "settings/setup-model.ts"];

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true, recursive: true })
    .filter((entry) => entry.isFile() && /\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name))
    .map((entry) => join(entry.parentPath, entry.name));
}

const placeholders = (text: string) => [...text.matchAll(/(?<!\b(?:\d+|other)\s*)\{(\w+)\s*[,}]/g)].map((match) => match[1]).sort();

describe("messages", () => {
  const viLeaves = leaves(vi);
  const enLeaves = leaves(en);

  it("has the same keys in Vietnamese and English", () => {
    expect([...enLeaves.keys()].sort()).toEqual([...viLeaves.keys()].sort());
  });

  it("uses the same placeholders and tags in both languages", () => {
    for (const [key, text] of viLeaves) {
      expect(placeholders(enLeaves.get(key) ?? ""), key).toEqual(placeholders(text));
      expect((enLeaves.get(key) ?? "").match(/<\/?\w+>/g), key).toEqual(text.match(/<\/?\w+>/g));
    }
  });

  it("has no empty text and no middle dot used as a separator", () => {
    for (const [key, text] of [...viLeaves, ...enLeaves]) {
      expect(text.trim(), key).not.toBe("");
      expect(text, key).not.toContain("\u00b7");
    }
  });

  it("no CLI command outside the screens of machines", () => {
    for (const [key, text] of [...viLeaves, ...enLeaves]) {
      if (MACHINE_KEYS.some((prefix) => key.startsWith(prefix))) continue;
      expect(text, key).not.toMatch(CLI);
    }
    const components = fileURLToPath(new URL("../src/components", import.meta.url));
    for (const file of sources(components)) {
      const path = file.slice(components.length + 1);
      if (MACHINE_FILES.some((allowed) => path.startsWith(allowed))) continue;
      expect(readFileSync(file, "utf8"), path).not.toMatch(CLI);
    }
  });

  it("is written in Vietnamese with diacritics", () => {
    expect(vi.login.github).toBe("Đăng nhập bằng GitHub");
    expect(vi.states.forbiddenTitle).toBe("Bạn không có quyền xem trang này");
  });
});
