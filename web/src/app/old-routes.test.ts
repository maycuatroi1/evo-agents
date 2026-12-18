import { readdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { beforeEach, describe, expect, it, vi } from "vitest";

import { credentialTabOf } from "@/components/accounts/tabs";

import nextConfig from "../../next.config";

const nav = vi.hoisted(() => ({ to: null as string | null }));

vi.mock("next/navigation", () => ({
  redirect: (url: string) => {
    nav.to = url;
    throw new Error("NEXT_REDIRECT");
  },
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND");
  },
}));

const OPENS = [
  "/",
  "/admin",
  "/admin/audit",
  "/admin/branding",
  "/admin/credentials",
  "/admin/diagnostics",
  "/admin/features",
  "/admin/invites",
  "/admin/market",
  "/admin/market/seller",
  "/admin/members",
  "/admin/members/[login]",
  "/admin/plugins",
  "/admin/plugins/[name]",
  "/admin/tokens",
  "/chats",
  "/chats/[id]",
  "/credentials",
  "/credentials/[name]",
  "/inbox",
  "/market/[source]/[plugin]",
  "/memories",
  "/memories/[id]",
  "/org",
  "/p/[project]",
  "/p/[project]/agents",
  "/p/[project]/agents/[handle]",
  "/p/[project]/browser",
  "/p/[project]/cron-jobs",
  "/p/[project]/curator",
  "/p/[project]/curator/charter",
  "/p/[project]/curator/graph",
  "/p/[project]/curator/history",
  "/p/[project]/curator/proposals",
  "/p/[project]/curator/proposals/[id]",
  "/p/[project]/curator/runtime",
  "/p/[project]/goals",
  "/p/[project]/goals/[ref]",
  "/p/[project]/insights",
  "/p/[project]/kg",
  "/p/[project]/kg/answers/[id]",
  "/p/[project]/kg/builds",
  "/p/[project]/kg/cluster",
  "/p/[project]/kg/node",
  "/p/[project]/kg/review",
  "/p/[project]/kg/upload",
  "/p/[project]/loop",
  "/p/[project]/loop/items/[id]",
  "/p/[project]/memories",
  "/p/[project]/memories/[id]",
  "/p/[project]/merge-queue",
  "/p/[project]/merge-queue/figures",
  "/p/[project]/merge-queue/policy",
  "/p/[project]/notifications",
  "/p/[project]/opportunities",
  "/p/[project]/opportunities/[ref]",
  "/p/[project]/plans",
  "/p/[project]/plans/[planId]",
  "/p/[project]/plans/[planId]/revisions",
  "/p/[project]/plans/[planId]/steps/[stepKey]",
  "/p/[project]/plugins",
  "/p/[project]/plugins/[name]",
  "/p/[project]/problems",
  "/p/[project]/problems/[ref]",
  "/p/[project]/releases",
  "/p/[project]/rules",
  "/p/[project]/runs",
  "/p/[project]/runs/[id]",
  "/p/[project]/runs/[id]/diff",
  "/p/[project]/settings",
  "/p/[project]/skills",
  "/p/[project]/skills/[name]",
  "/p/[project]/systems",
  "/p/[project]/systems/[slug]",
  "/p/[project]/systems/[slug]/traces/[id]",
  "/p/[project]/x/[plugin]",
  "/p/[project]/x/[plugin]/[page]/[[...rest]]",
  "/p/[project]/x/canvas/canvases",
  "/p/[project]/x/canvas/canvases/[slug]",
  "/p/[project]/x/canvas/canvases/[slug]/baselines/[number]",
  "/p/[project]/x/canvas/canvases/[slug]/claims/[ref]",
  "/p/[project]/x/docs/documents",
  "/p/[project]/x/docs/documents/[slug]",
  "/p/[project]/x/docs/documents/[slug]/edit",
  "/p/[project]/x/docs/documents/[slug]/history",
  "/p/[project]/x/docs/new",
  "/p/[project]/x/srs/conflicts",
  "/p/[project]/x/srs/documents",
  "/p/[project]/x/srs/documents/[slug]",
  "/p/[project]/x/srs/documents/[slug]/comments",
  "/p/[project]/x/srs/documents/[slug]/compare",
  "/p/[project]/x/srs/documents/[slug]/items/[ref]",
  "/p/[project]/x/srs/documents/[slug]/versions",
  "/p/[project]/x/srs/documents/[slug]/versions/[number]",
  "/p/[project]/x/srs/documents/[slug]/versions/[number]/cases/[key]",
  "/p/[project]/x/srs/import",
  "/p/[project]/x/srs/reviews",
  "/p/[project]/x/tasks/backlog",
  "/p/[project]/x/tasks/board",
  "/p/[project]/x/tasks/board/[ref]",
  "/p/[project]/x/tasks/board/new",
  "/p/[project]/x/tasks/import",
  "/p/[project]/x/tasks/mine",
  "/projects/new",
  "/settings/autonomy",
  "/settings/notifications",
  "/skills",
  "/skills/[name]",
  "/today",
  "/workers",
  "/workers/[id]",
  "/workers/machines/[key]",
  "/workers/pools",
  "/workers/pools/[name]",
];

const PAGE_REDIRECTS: Record<string, string> = {
  "/market": "/p/{selected}/plugins?tab=discover",
  "/p/[project]/decide": "/inbox?project=[project]",
  "/p/[project]/signals": "/p/[project]/goals?tab=signals",
};

const CONFIG_REDIRECTS: Record<string, string> = {
  "/monitor": "/today",
  "/accounts": "/credentials",
  "/secrets": "/credentials?tab=secrets",
};

const APP = path.join(path.dirname(fileURLToPath(import.meta.url)), "(app)");

function pages(dir: string, at = ""): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    if (entry.isDirectory()) return pages(path.join(dir, entry.name), `${at}/${entry.name}`);
    return entry.name === "page.tsx" ? [at || "/"] : [];
  });
}

async function landing(page: () => Promise<unknown>): Promise<string | null> {
  nav.to = null;
  await page().catch(() => undefined);
  return nav.to;
}

beforeEach(() => {
  nav.to = null;
});

describe("old routes", () => {
  it("lists every page of the app, each opening itself or sending to its new place, and only the unknown path is missing", () => {
    const found = pages(APP).filter((route) => route !== "/[...missing]").sort();
    expect(found).toEqual([...OPENS, ...Object.keys(PAGE_REDIRECTS)].sort());
    for (const source of Object.keys(CONFIG_REDIRECTS)) expect(found).not.toContain(source);
  });

  it("sends the routes that have no page any more to their new place, keeping the query string", async () => {
    const redirects = (await nextConfig.redirects?.()) ?? [];
    for (const [source, destination] of Object.entries(CONFIG_REDIRECTS)) {
      const entry = redirects.find((item) => item.source === source);
      expect(entry?.destination).toBe(destination);
      expect(entry).not.toHaveProperty("has");
    }
  });

  it("sends Decisions to the project's Inbox and Signals to the Goals tab, with the query they came with", async () => {
    const params = Promise.resolve({ project: "demo" });
    const { default: decide } = await import("./(app)/p/[project]/decide/page");
    expect(await landing(() => decide({ params, searchParams: Promise.resolve({}) }))).toBe("/inbox?project=demo");
    expect(await landing(() => decide({ params, searchParams: Promise.resolve({ kind: "gate", project: "other" }) }))).toBe(
      "/inbox?project=demo&kind=gate",
    );
    const { default: signals } = await import("./(app)/p/[project]/signals/page");
    expect(await landing(() => signals({ params, searchParams: Promise.resolve({ key: "churn" }) }))).toBe(
      "/p/demo/goals?tab=signals&key=churn",
    );
  });

  it("opens the new Credentials tab an old ?tab= link names, Overview by default", () => {
    const opens = (link: string) => credentialTabOf(new URL(link, "https://hub.test").searchParams.get("tab"));
    expect(opens("/credentials")).toBe("overview");
    expect(opens("/credentials?tab=providers")).toBe("models");
    expect(opens("/credentials?tab=models")).toBe("models");
    expect(opens("/credentials?tab=services")).toBe("secrets");
    expect(opens("/credentials?tab=secrets")).toBe("secrets");
    expect(opens("/credentials?tab=rotation")).toBe("pools");
    expect(opens("/credentials?tab=sharing")).toBe("sharing");
    expect(opens("/credentials?tab=unknown")).toBe("overview");
  });

  it("keeps the tab of an old /accounts or /secrets link through the redirect", async () => {
    const redirects = (await nextConfig.redirects?.()) ?? [];
    const accounts = redirects.find((item) => item.source === "/accounts");
    const secrets = redirects.find((item) => item.source === "/secrets");
    const landed = (destination: string, query: string) => {
      const url = new URL(destination, "https://hub.test");
      for (const [key, value] of new URLSearchParams(query)) if (!url.searchParams.has(key)) url.searchParams.set(key, value);
      return credentialTabOf(url.searchParams.get("tab"));
    };
    expect(landed(accounts?.destination ?? "", "tab=rotation")).toBe("pools");
    expect(landed(accounts?.destination ?? "", "tab=providers")).toBe("models");
    expect(landed(accounts?.destination ?? "", "")).toBe("overview");
    expect(landed(secrets?.destination ?? "", "")).toBe("secrets");
  });
});
