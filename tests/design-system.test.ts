import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AgentName, AgentShape } from "@/components/ui/AgentMark";
import { ArtifactFrame } from "@/components/ui/ArtifactFrame";
import { AGENTS, AGENT_SHAPES } from "@/lib/design/agents";
import { appendToken, insertToken, triggerAt } from "@/lib/design/composer";
import { NAV, activeNav, navFor } from "@/lib/design/nav";
import { DEFAULT_THEME, TOKENS } from "@/lib/design/tokens";
import { hasPrefs, prefsKey, readPrefs, writePrefs } from "@/lib/prefs";

describe("agent identity", () => {
  it("gives the six agents six different shapes, each with a colour token and a name", () => {
    expect(AGENTS.map((a) => [a.name, a.shape])).toEqual([
      ["Lead", "circle"],
      ["Brand Guardian", "square"],
      ["Compliance", "shield"],
      ["Copywriter", "diamond"],
      ["Visual", "star"],
      ["Producer", "triangle"],
    ]);
    expect(new Set(AGENTS.map((a) => a.shape)).size).toBe(AGENT_SHAPES.length);
    for (const a of AGENTS) expect(TOKENS[a.color].role).toBe("graphic");
  });

  it("never shows an agent by colour alone", () => {
    for (const a of AGENTS) {
      const named = renderToStaticMarkup(createElement(AgentName, { agent: a.id }));
      expect(named).toContain(`data-shape="${a.shape}"`);
      expect(named).toContain(`var(--${a.color})`);
      expect(named).toContain(`>${a.name}<`);
      expect(renderToStaticMarkup(createElement(AgentShape, { agent: a.id, label: true }))).toContain(`aria-label="${a.name}"`);
    }
  });
});

describe("the frame navigation", () => {
  it("lists Home, Threads, Crew, Video, Curator, Graph, Connectors and Library in that order", () => {
    expect(NAV.map((n) => n.id)).toEqual(["home", "threads", "crew", "video", "flow", "curator", "graph", "rules", "skills", "connectors", "budgets", "access", "pilot", "library"]);
  });

  it("shows Connectors to admins only", () => {
    expect(navFor(true).map((n) => n.id)).toContain("connectors");
    expect(navFor(false).map((n) => n.id)).not.toContain("connectors");
    expect(navFor(true).map((n) => n.id)).toContain("access");
    expect(navFor(false).map((n) => n.id)).not.toContain("access");
    expect(navFor(true).map((n) => n.id)).toContain("budgets");
    expect(navFor(false).map((n) => n.id)).not.toContain("budgets");
    // Budgets follows the budget permission, not the admin role.
    expect(navFor(false, false, { budget: true }).map((n) => n.id)).toContain("budgets");
    expect(navFor(true, false, { budget: false }).map((n) => n.id)).not.toContain("budgets");
    // The Pilot screen is a workspace admin's, as Access is.
    expect(navFor(true, false).map((n) => n.id)).toContain("pilot");
    expect(navFor(false).map((n) => n.id)).not.toContain("pilot");
    expect(navFor(false).length).toBe(NAV.length - 4);
    // An admin of the app runs Access; the connector keys and routing stay with the hub's admins.
    expect(navFor(true, false).map((n) => n.id)).toContain("access");
    expect(navFor(true, false).map((n) => n.id)).not.toContain("connectors");
    expect(activeNav("/connectors")).toBe("connectors");
    expect(activeNav("/access")).toBe("access");
    expect(activeNav("/pilot/abc")).toBe("pilot");
  });

  it("marks the section of a page", () => {
    expect(activeNav("/")).toBe("home");
    expect(activeNav("/create/abc")).toBe("threads");
    expect(activeNav("/brand-brain")).toBe("library");
    expect(activeNav("/review")).toBe("library");
    expect(activeNav("/curator")).toBe("curator");
    expect(activeNav("/creative")).toBeNull();
  });
});

describe("the composer triggers", () => {
  it("opens agents on @ and actions on / at a line start", () => {
    expect(triggerAt("hi @Co", 6)).toEqual({ kind: "@", query: "Co", start: 3 });
    expect(triggerAt("/sc", 3)).toEqual({ kind: "/", query: "sc", start: 0 });
    expect(triggerAt("a\n/", 3)).toEqual({ kind: "/", query: "", start: 2 });
    expect(triggerAt("and/or", 6)).toBeNull();
    expect(triggerAt("mail@x", 6)).toBeNull();
    expect(triggerAt("hi there", 8)).toBeNull();
  });

  it("inserts the picked token and a chip's token", () => {
    const t = triggerAt("ask @co now", 7)!;
    expect(insertToken("ask @co now", t, "Copywriter")).toEqual({ text: "ask @Copywriter  now", caret: 16 });
    expect(appendToken("", "/score")).toBe("/score ");
    expect(appendToken("hi", "@Visual")).toBe("hi @Visual ");
  });
});

describe("the theme", () => {
  it("is dark by default and remembered per person", () => {
    expect(DEFAULT_THEME).toBe("dark");
    expect(readPrefs(undefined, null).theme).toBe("dark");
    const raw = writePrefs(undefined, "linh", { theme: "light", locale: "vi" });
    expect(readPrefs(raw, "linh").theme).toBe("light");
    expect(hasPrefs(raw, "linh")).toBe(true);
    expect(hasPrefs(raw, "an")).toBe(false);
    expect(decodeURIComponent(raw)).not.toContain("linh");
    expect(prefsKey(null)).toBe("_");
  });

  it("falls back to the signed-out choice for a person without one", () => {
    const raw = writePrefs(undefined, null, { theme: "light", locale: "en" });
    expect(readPrefs(raw, "linh")).toEqual({ theme: "light", locale: "en" });
  });

  it("keeps a few people at most", () => {
    let raw = "";
    for (let i = 0; i < 20; i++) raw = writePrefs(raw, `p${i}`, { theme: "dark", locale: "vi" });
    expect(Object.keys(JSON.parse(decodeURIComponent(raw))).length).toBeLessThanOrEqual(8);
    expect(hasPrefs(raw, "p19")).toBe(true);
  });
});

describe("the artifact frame", () => {
  it("lays the content on a paper sheet in the language it was written in", () => {
    const html = renderToStaticMarkup(createElement(ArtifactFrame, { title: "Angle B", version: "v3", lang: "vi", children: "Đi đâu cũng biết trước" }));
    expect(html).toContain("bg-paper");
    expect(html).toContain("text-paper-ink");
    expect(html).toContain('lang="vi"');
  });
});
