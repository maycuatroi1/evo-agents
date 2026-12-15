import { describe, expect, it } from "vitest";

import { menuPages } from "@/lib/plugin-pages";
import type { PluginPage, ProjectPlugin } from "@/lib/plugin-queries";

import {
  countText,
  HOME_NAV,
  homeActive,
  HUB_NAV,
  isActive,
  NAV_GROUPS,
  NAV_SECTIONS,
  navRows,
  navShown,
  parseNavGroups,
  pluginArea,
  PROJECT_NAV,
  projectHref,
  sectionItems,
} from "./nav";
import { activeRunCount } from "./nav-counts";
import { fitMenu, MENU_MAX, type NavLink } from "./nav-links";

describe("nav", () => {
  it("names the feature a hub admin may turn off on the items it hides", () => {
    const tagged = [...HOME_NAV, ...PROJECT_NAV, ...HUB_NAV].filter((item) => item.feature);
    expect(tagged.map((item) => [item.label, item.feature])).toEqual([
      ["kg", "kg"],
      ["curator", "curator"],
      ["chats", "chats"],
      ["market", "market"],
    ]);
  });

  it("names what a project must hold before the menu shows an item", () => {
    expect(PROJECT_NAV.filter((item) => item.setup).map((item) => [item.label, item.setup])).toEqual([
      ["cronJobs", "cron_jobs"],
      ["mergeQueue", "merge_queue"],
      ["releases", "releases"],
      ["curator", "curator"],
      ["browser", "browser"],
    ]);
  });

  it("hides an item of a feature the project has not set up, unless its page is open or the setup is unknown", () => {
    const setup = { project: "demo", features: [{ id: "releases" as const, ready: false }, { id: "cron_jobs" as const, ready: true }] };
    const features = { features: [{ id: "curator" as const, layers: ["instance" as const, "project" as const], enabled: true }], projects: [{ project: "demo", values: { curator: false } }] };
    expect(navShown(undefined, setup, { setup: "releases" }, "demo")).toBe(false);
    expect(navShown(undefined, setup, { setup: "releases" }, "demo", true)).toBe(true);
    expect(navShown(undefined, setup, { setup: "cron_jobs" }, "demo")).toBe(true);
    expect(navShown(undefined, setup, { setup: "releases" }, "other")).toBe(true);
    expect(navShown(undefined, undefined, { setup: "releases" }, "demo")).toBe(true);
    expect(navShown(features, setup, { feature: "curator", setup: "curator" }, "demo", true)).toBe(false);
  });

  it("builds project links", () => {
    expect(projectHref("demo")).toBe("/p/demo");
    expect(projectHref("demo", "plans")).toBe("/p/demo/plans");
  });

  it("marks the current page, and a section for its subpages", () => {
    expect(isActive("/", "/", false)).toBe(true);
    expect(isActive("/admin", "/", false)).toBe(false);
    expect(isActive("/admin/users", "/admin", false)).toBe(true);
    expect(isActive("/administrator", "/admin", false)).toBe(false);
    expect(isActive("/p/demo/plans", "/p/demo", true)).toBe(false);
    expect(isActive("/p/demo", "/p/demo", true)).toBe(true);
  });

  it("puts the project's pages in the role menu: Overview, the tabs of Goals, Work, Knowledge and Agents, Delivery and Apps, settings for its admins", () => {
    expect(HOME_NAV.map((item) => [item.label, item.href, item.count ?? null])).toEqual([
      ["home", "/", "unreadChats"],
      ["inbox", "/inbox", "openDecisions"],
    ]);
    const place = (item: (typeof PROJECT_NAV)[number]) => item.section ?? item.group ?? (item.adminOnly ? "admin" : "top");
    expect(PROJECT_NAV.map((item) => [item.label, place(item)])).toEqual([
      ["overview", "top"],
      ["goals", "goals"],
      ["problems", "goals"],
      ["opportunities", "goals"],
      ["plans", "work"],
      ["loop", "work"],
      ["runs", "work"],
      ["insights", "work"],
      ["cronJobs", "work"],
      ["mergeQueue", "delivery"],
      ["releases", "delivery"],
      ["kg", "knowledge"],
      ["memories", "knowledge"],
      ["rules", "knowledge"],
      ["skills", "knowledge"],
      ["systems", "agents"],
      ["agents", "agents"],
      ["curator", "agents"],
      ["browser", "agents"],
      ["plugins", "apps"],
      ["projectSettings", "admin"],
    ]);
    expect(sectionItems("work").map((item) => item.label)).toEqual(["plans", "loop", "runs", "insights", "cronJobs"]);
    expect(Object.keys(NAV_SECTIONS)).toEqual(["goals", "work", "knowledge", "agents"]);
    expect(HUB_NAV.map((item) => [item.label, item.place])).toEqual([
      ["today", "home"],
      ["chats", "home"],
      ["workers", "avatar"],
      ["credentials", "avatar"],
      ["org", "avatar"],
      ["myMemories", "avatar"],
      ["globalSkills", "avatar"],
      ["market", "none"],
      ["admin", "admin"],
    ]);
    expect(HUB_NAV.filter((item) => item.adminOnly).map((item) => item.label)).toEqual(["admin"]);
  });

  it("keeps Home active on Today and the group chats, which are parts of it", () => {
    expect(homeActive("/")).toBe(true);
    expect(homeActive("/today")).toBe(true);
    expect(homeActive("/chats/12")).toBe(true);
    expect(homeActive("/inbox")).toBe(false);
  });

  it("keeps the items of a fold next to each other", () => {
    const groups = PROJECT_NAV.map((item) => item.group ?? null);
    for (const group of Object.keys(NAV_GROUPS)) {
      const at = groups.flatMap((name, index) => (name === group ? [index] : []));
      if (at.length) expect(at.at(-1)! - at[0] + 1).toBe(at.length);
    }
  });

  it("rows a section: items on their own, a fold at its first item, and a fold of one as its item", () => {
    const rows = navRows([
      { id: 1 },
      { id: 2, group: "delivery" as const },
      { id: 3, group: "delivery" as const },
      { id: 4 },
      { id: 5, group: "apps" as const },
    ]);
    expect(rows).toEqual([
      { kind: "item", item: { id: 1 } },
      { kind: "group", group: "delivery", items: [{ id: 2, group: "delivery" }, { id: 3, group: "delivery" }] },
      { kind: "item", item: { id: 4 } },
      { kind: "item", item: { id: 5, group: "apps" } },
    ]);
  });

  it("reads the open folds from the cookie: both open until closed, leaving out unknown names", () => {
    const open = ["delivery", "apps"];
    expect(parseNavGroups(undefined)).toEqual(open);
    expect(parseNavGroups("")).toEqual(open);
    expect(parseNavGroups(encodeURIComponent("apps,apps,bogus"))).toEqual(open);
    expect(parseNavGroups(encodeURIComponent("-delivery,-bogus,business"))).toEqual(["apps"]);
    expect(parseNavGroups("%E0%A4%A")).toEqual(open);
  });

  it("puts a plugin's page under the item of the area its manifest names, and in Apps when it names none the menu has", () => {
    expect(pluginArea("business")).toBe("goals");
    expect(pluginArea("development")).toBe("work");
    expect(pluginArea("knowledge")).toBe("knowledge");
    expect(pluginArea("improvement")).toBe("agents");
    expect(pluginArea(null)).toBe("apps");
    expect(pluginArea(undefined)).toBe("apps");
    expect(pluginArea("settings")).toBe("apps");
    expect(pluginArea("constructor")).toBe("apps");
  });

  it("writes a count up to 99, then 99+", () => {
    expect(countText(1)).toBe("1");
    expect(countText(99)).toBe("99");
    expect(countText(100)).toBe("99+");
  });
});

function boardPlugin(name: string, extra: Partial<ProjectPlugin> = {}): ProjectPlugin {
  const board: PluginPage = {
    name: "board",
    title: "Board",
    description: "",
    icon: "puzzle",
    menu: true,
    native: false,
    url: `/v1/plugin-ui/p/demo/1.a/${name}.html`,
    pinned: false,
  };
  return {
    name,
    title: name,
    description: "",
    tier: "isolated",
    publisher: "acme",
    version: "1.0.0",
    state: "installed",
    disabled_reason: null,
    enabled: true,
    builtin: false,
    permissions: [],
    granted: [],
    pending: [],
    config_schema: null,
    pages: [board],
    enabled_by: null,
    enabled_at: null,
    granted_by: null,
    granted_at: null,
    ...extra,
  };
}

describe("plugin menu", () => {
  it("gives an enabled plugin missing a required config field no page until the field is set", () => {
    const plugins = [
      boardPlugin("ready", { missing_config: [] }),
      boardPlugin("unset", { missing_config: ["token"] }),
      boardPlugin("older"),
    ];
    expect(menuPages(plugins).map(({ plugin }) => plugin.name)).toEqual(["ready", "older"]);
  });
});

describe("menu of 15 items", () => {
  const link = (key: string, extra: Partial<NavLink> = {}): NavLink => ({
    key,
    testId: `nav-${key}`,
    name: key,
    icon: null,
    href: `/p/demo/${key}` as NavLink["href"],
    active: false,
    value: null,
    ...extra,
  });
  const page = (key: string, extra: Partial<NavLink> = {}) => link(key, { plugin: true, group: "apps", ...extra });
  const core = ["overview", "goals", "work", "mergeQueue", "releases", "knowledge", "agents"].map((key) => link(key));
  const plugins = link("plugins", { group: "apps" });

  it("keeps the Apps pages of plugins only while the menu holds 15 items, then marks Plugins for a page left out", () => {
    const pages = Array.from({ length: 12 }, (_, at) => page(`p${at}`, { active: at === 11 }));
    const fitted = fitMenu([...core, ...pages, plugins], MENU_MAX - 2);
    expect(fitted).toHaveLength(13);
    expect(fitted.filter((item) => item.plugin).map((item) => item.key)).toEqual(["p0", "p1", "p2", "p3", "p4"]);
    expect(fitted.find((item) => item.key === "plugins")?.active).toBe(true);
  });

  it("lists the pinned pages alone once an admin pinned one, within 15 items for every role", () => {
    const pages = Array.from({ length: 30 }, (_, at) => page(`p${at}`, { pinned: at % 10 === 3 }));
    const admin = [...core, ...pages, plugins, link("projectSettings")];
    const fitted = fitMenu(admin, MENU_MAX - 3);
    expect(fitted.filter((item) => item.plugin).map((item) => item.key)).toEqual(["p3", "p13", "p23"]);
    expect(fitted.length + 3).toBeLessThanOrEqual(15);
    expect(fitted.find((item) => item.key === "plugins")?.active).toBe(false);
  });
});

describe("nav counts", () => {
  it("counts the runs in an active state, from the counts of every state", () => {
    const counts = {
      queued: 1,
      leased: 1,
      running: 2,
      interactive: 1,
      verifying: 1,
      waiting: 1,
      review: 1,
      parked: 1,
      done: 7,
      failed: 3,
      lost: 2,
      cancelled: 4,
      idle: 0,
      ended: 0,
    };
    expect(activeRunCount({ counts })).toBe(9);
  });

});
