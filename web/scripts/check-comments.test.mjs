import { describe, expect, it } from "vitest";

import {
  checkComments,
  commentLines,
  comments,
  compareCommentsBaselines,
  formatCommentsBaseline,
  strip,
} from "../eslint/comments.mjs";

const source = [
  "// eslint-disable-next-line no-console",
  "/** What it is. */",
  "export const url = 'http://example.com/x'; // the port is the hub's",
  "const pattern = /\\/\\/ not a comment/;",
  "const text = `// nor this ${url}`;",
  "/* a block",
  "   over two lines */",
  "",
].join("\n");

describe("comment gate", () => {
  it("reads comments with TypeScript's scanner, not in strings, templates or regular expressions", () => {
    expect(comments(source).map((comment) => [comment.text.slice(0, 12), comment.directive])).toEqual([
      ["// eslint-di", true],
      ["/** What it ", false],
      ["// the port ", false],
      ["/* a block\n ", false],
    ]);
    expect(commentLines(source, "file.ts")).toBe(4);
  });

  it("skips JSX text and counts a comment in braces", () => {
    const jsx = "export const A = () => (\n  <p>\n    // shown as text\n    {/* hidden */}\n  </p>\n);\n";
    expect(commentLines(jsx, "a.tsx")).toBe(1);
  });

  it("holds each file to max(baseline, 2) and refuses an entry looser than the code", () => {
    expect(checkComments({ "a.ts": 2, "b.ts": 5 }, { "b.ts": 5 })).toEqual([]);
    expect(checkComments({ "a.ts": 3 }, {})).toHaveLength(1);
    expect(checkComments({ "b.ts": 4 }, { "b.ts": 5 })).toHaveLength(1);
    expect(checkComments({}, { "gone.ts": 5 })).toHaveLength(1);
    expect(JSON.parse(formatCommentsBaseline({ "a.ts": 2, "b.ts": 3 }))).toEqual({ files: { "b.ts": 3 } });
  });

  it("lets the baseline only shrink against main", () => {
    expect(compareCommentsBaselines({ "a.ts": 5 }, { "a.ts": 4 })).toEqual([]);
    expect(compareCommentsBaselines({ "a.ts": 5 }, { "a.ts": 6, "b.ts": 3 })).toHaveLength(2);
  });
});

describe("strip", () => {
  it("keeps the test environment pragma of a test file", () => {
    for (const pragma of ["// @vitest-environment jsdom", "/** @vitest-environment jsdom */", "// @jest-environment jsdom"]) {
      const text = `${pragma}\nimport { it } from "vitest";\n`;
      expect(strip(text, "a.test.tsx").text).toBe(text);
    }
  });

  it("drops JSDoc, blocks and runs of line comments, keeps directives and a lone line", () => {
    const text = [
      "/** Doc. */",
      "export function f() {",
      "  // one",
      "  // two",
      "  const a = 1; // eslint-disable-line no-console",
      "",
      "  // the only reason",
      "  return a;",
      "}",
      "",
    ].join("\n");
    const { text: out } = strip(text, "f.ts");
    expect(out).toBe(
      [
        "export function f() {",
        "  const a = 1; // eslint-disable-line no-console",
        "",
        "  // the only reason",
        "  return a;",
        "}",
        "",
      ].join("\n"),
    );
    expect(strip(out, "f.ts").text).toBe(out);
  });

  it("removes every comment of a test and a JSX comment with its braces", () => {
    expect(strip("// why\nit('x', () => {});\n", "e2e/a.spec.ts").text).toBe("it('x', () => {});\n");
    expect(strip("const a = (\n  <p>\n    {/* note */}\n    x\n  </p>\n);\n", "a.tsx").text).toBe(
      "const a = (\n  <p>\n    x\n  </p>\n);\n",
    );
  });

  it("keeps JSDoc that TypeScript reads", () => {
    const text = "/** @type {import('next').NextConfig} */\nconst config = {};\n";
    expect(strip(text, "next.config.mjs").text).toBe(text);
  });
});
