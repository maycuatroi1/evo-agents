// @vitest-environment jsdom
import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderVi } from "@/test/render";

import { SafeMarkdown } from "./markdown";

function linkOf(text: string): HTMLAnchorElement | null {
  return screen.queryByRole("link", { name: new RegExp(`^${text}`) }) as HTMLAnchorElement | null;
}

describe("links in SafeMarkdown", () => {
  it("opens a hub path in the app, the way the live view link of a login decision does", () => {
    renderVi(<SafeMarkdown>{"[open the browser of run #7](/p/evo/runs/7)"}</SafeMarkdown>);
    expect(linkOf("open the browser of run #7")?.getAttribute("href")).toBe("/p/evo/runs/7");
    expect(linkOf("open the browser of run #7")?.hasAttribute("target")).toBe(false);
  });

  it("keeps a backslash after the first slash on the hub, where it cannot leave the origin", () => {
    renderVi(<SafeMarkdown>{"[x](/\\evil.example)"}</SafeMarkdown>);
    expect(linkOf("x")?.getAttribute("href")).toBe("/%5Cevil.example");
  });

  it.each([
    ["a protocol-relative link", "[x](//evil.example/steal)"],
    ["a link with a tab after the first slash", "[x](/\t/evil.example)"],
    ["a javascript link", "[x](javascript:alert(1))"],
    ["a data link", "[x](data:text/html,<script>alert(1)</script>)"],
    ["an unknown scheme", "[x](ftp://files.example/a)"],
  ])("keeps %s as plain text", (_label, markdown) => {
    renderVi(<SafeMarkdown>{markdown}</SafeMarkdown>);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByTestId("memory-markdown").textContent).toContain("x");
  });

  it("keeps https links in a new tab and mailto and fragment links as they are", () => {
    renderVi(
      <SafeMarkdown>
        {"[site](https://example.com/a) [mail](mailto:ops@example.com) [top](#notes)"}
      </SafeMarkdown>,
    );
    const site = linkOf("site");
    expect(site?.getAttribute("href")).toBe("https://example.com/a");
    expect(site?.getAttribute("target")).toBe("_blank");
    expect(linkOf("mail")?.getAttribute("href")).toBe("mailto:ops@example.com");
    expect(linkOf("top")?.getAttribute("href")).toBe("#notes");
  });
});
