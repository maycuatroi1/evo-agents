// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, screen, within } from "@testing-library/react";
import { beforeAll, describe, expect, it, vi } from "vitest";

import type { CapacityPool } from "@/components/live/capacity-model";
import { queryKeys } from "@/lib/queries";
import { renderVi } from "@/test/render";

import { agentAccountKeys, type ListedAgentAccount } from "./agent-queries";
import { cleanupRows, credentialItems, overviewFigures, poolQuotas, spendByCredential, spendByMember } from "./overview-model";
import type { Notification, Secret } from "./overview-queries";
import { OverviewTab } from "./overview-tab";
import type { Account } from "./queries";

vi.mock("next/navigation", () => ({ usePathname: () => "/credentials", useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }) }));

beforeAll(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

const NOW = Date.parse("2026-12-01T00:00:00Z");
const DAY = 24 * 3600 * 1000;
const iso = (offsetDays: number) => new Date(NOW + offsetDays * DAY).toISOString();

const principal = (name: string, runs: number, cost: number) => ({
  principal: name,
  runs_24h: 0,
  runs_7d: runs,
  runs_month: runs,
  cost_24h_usd: 0,
  cost_7d_usd: cost,
  cost_month_usd: cost,
});

function account(name: string, patch: Partial<Account> = {}): Account {
  return {
    name,
    env_var: "CLAUDE_CODE_OAUTH_TOKEN",
    provider: "claude",
    category: "model",
    auth: "token",
    projects: ["demo"],
    workers: [],
    pools: [],
    weight: 1,
    priority: 0,
    paused_at: null,
    cooldown_until: null,
    cooldown_reason: null,
    last_leased_at: null,
    expires_at: null,
    state: "ready",
    last_usage: null,
    last_usage_at: iso(-1),
    runs_24h: 0,
    runs_7d: 0,
    cost_24h_usd: 0,
    cost_7d_usd: 0,
    held_by: [],
    shares: [],
    cost_by_principal: [],
    ...patch,
  };
}

function secret(name: string, patch: Partial<Secret> = {}): Secret {
  return {
    name,
    kind: "env",
    env_var: name.toUpperCase(),
    url_prefix: null,
    username: null,
    projects: ["demo"],
    workers: [],
    pools: [],
    expires_at: null,
    created_at: iso(-30),
    updated_at: iso(-30),
    shares: [],
    ...patch,
  };
}

function notice(id: number, patch: Partial<Notification> = {}): Notification {
  return {
    id,
    kind: "notice",
    notice_kind: "credential_expiry",
    project: null,
    run_id: null,
    decision_id: null,
    decision_state: null,
    item_state: "open",
    title: `Credential ${id} ends soon`,
    body: null,
    details: null,
    link: "/credentials?tab=secrets",
    created_at: iso(-1),
    read_at: null,
    report: false,
    ...patch,
  };
}

function pool(id: string, weekly: number | null, patch: Partial<CapacityPool> = {}): CapacityPool {
  return {
    id,
    provider: "claude",
    accounts: 2,
    ready: 2,
    cooling: 0,
    session: null,
    weekly: weekly === null ? null : { percent: weekly, resets_at: iso(3) },
    reported_at: iso(0),
    ...patch,
  };
}

function agentAccount(name: string, paused: boolean): ListedAgentAccount {
  return { name, project: "demo", handle: "builder", paused_at: paused ? iso(-2) : null } as ListedAgentAccount;
}

const ACCOUNTS: Account[] = [
  account("claude-main", { runs_7d: 6, cost_7d_usd: 12.5, cost_by_principal: [principal("minh-le", 4, 10), principal("lan-tran", 2, 2.5)] }),
  account("claude-spare", { state: "cooling", last_usage_at: iso(-9), cost_by_principal: [] }),
  account("claude-new", { last_usage_at: null }),
  account("claude-off", { state: "paused", last_usage_at: null }),
  account("openai-team", { provider: "openai", env_var: "OPENAI_API_KEY", runs_7d: 3, cost_7d_usd: 4, cost_by_principal: [principal("minh-le", 3, 4)] }),
  account("gitlab-bot", { provider: "gitlab", category: "service", state: "expired", runs_7d: 9, cost_7d_usd: 99 }),
];

const SECRETS: Secret[] = [
  secret("deploy-key", { expires_at: iso(10) }),
  secret("far-key", { expires_at: iso(90) }),
  secret("scratch-a", { projects: [] }),
  secret("scratch-b", { projects: [] }),
];

describe("the figures of the Credentials overview", () => {
  it("counts model spend, ready Claude subscriptions, credentials ending within 30 days and Personal secrets", () => {
    expect(overviewFigures(ACCOUNTS, SECRETS, NOW)).toEqual({ spend7d: 16.5, claudeReady: 2, claudeTotal: 4, ending: 2, personal: 2 });
  });

  it("sums spend by credential and by member over model accounts only", () => {
    expect(spendByCredential(ACCOUNTS).map((row) => [row.name, row.cost7d])).toEqual([
      ["claude-main", 12.5],
      ["openai-team", 4],
    ]);
    expect(spendByMember(ACCOUNTS)).toEqual([
      { principal: "minh-le", runs7d: 7, cost7d: 14 },
      { principal: "lan-tran", runs7d: 2, cost7d: 2.5 },
    ]);
  });

  it("orders pools by weekly quota left, lowest first, and leaves an unreported pool last", () => {
    expect(poolQuotas([pool("gateway:openai", null), pool("env:CLAUDE_CODE_OAUTH_TOKEN", 70), pool("env:OTHER", 20)]).map((row) => [row.id, row.remaining])).toEqual([
      ["env:CLAUDE_CODE_OAUTH_TOKEN", 30],
      ["env:OTHER", 80],
      ["gateway:openai", null],
    ]);
  });

  it("keeps only open credential items from the Inbox", () => {
    const list = [notice(1), notice(2, { item_state: "settled" }), notice(3, { notice_kind: "run_failed" })];
    expect(credentialItems(list).map((item) => item.id)).toEqual([1]);
  });

  it("lists Personal secrets once, stale Claude usage, projects with agents but no pool, and paused agent accounts", () => {
    const rows = cleanupRows({
      accounts: ACCOUNTS,
      secrets: SECRETS,
      agentAccounts: [agentAccount("claude-agent", true), agentAccount("claude-live", false)],
      projects: [
        { project: "demo", agents: 3, pools: 0 },
        { project: "pooled", agents: 2, pools: 1 },
        { project: "empty", agents: 0, pools: 0 },
      ],
      now: NOW,
    });
    expect(rows.map((row) => row.key)).toEqual(["personal", "stale:claude-spare", "stale:claude-new", "pool:demo", "agent:demo/builder/claude-agent"]);
    expect(rows[0]).toMatchObject({ kind: "personal", count: 2 });
  });
});

function seeded(items: Notification[]) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(["secrets", "list"], SECRETS);
  client.setQueryData(["me", "notifications", "credential-items"], { notifications: items, total: items.length });
  client.setQueryData(["me", "capacity"], { pools: [pool("env:CLAUDE_CODE_OAUTH_TOKEN", 85, { ready: 0 })] });
  client.setQueryData(agentAccountKeys.everywhere, [agentAccount("claude-agent", true)]);
  client.setQueryData(queryKeys.whoami, { grants: [] });
  return client;
}

describe("the Credentials overview", () => {
  it("shows Needs you only when a credential item is open, with a link to where it is fixed", () => {
    const onOpen = vi.fn();
    const { unmount } = renderVi(
      <QueryClientProvider client={seeded([notice(7)])}>
        <OverviewTab accounts={ACCOUNTS} now={NOW} onOpen={onOpen} />
      </QueryClientProvider>,
    );
    expect(screen.getByTestId("overview-needs-you-count").textContent).toBe("1");
    expect(screen.getByTestId("overview-needs-you-title").textContent).toBe("Credential 7 ends soon");
    expect(screen.getByTestId("overview-needs-you-open").getAttribute("href")).toBe("/credentials?tab=secrets");
    unmount();

    renderVi(
      <QueryClientProvider client={seeded([notice(8, { item_state: "settled" })])}>
        <OverviewTab accounts={ACCOUNTS} now={NOW} onOpen={onOpen} />
      </QueryClientProvider>,
    );
    expect(screen.queryByTestId("overview-needs-you")).toBeNull();
  });

  it("shows the figures, spend, quota left by pool and one action for each cleanup row", () => {
    const onOpen = vi.fn();
    renderVi(
      <QueryClientProvider client={seeded([])}>
        <OverviewTab accounts={ACCOUNTS} now={NOW} onOpen={onOpen} />
      </QueryClientProvider>,
    );
    expect(screen.getByTestId("summary-claude-value").textContent).toBe("2 trên 4");
    expect(screen.getByTestId("summary-ending-value").textContent).toBe("2");
    expect(screen.getByTestId("summary-personal-value").textContent).toBe("2");
    expect(screen.getAllByTestId("overview-spend-credential-name").map((cell) => cell.textContent)).toEqual(["claude-main", "openai-team"]);
    expect(screen.getAllByTestId("overview-spend-member-name").map((cell) => cell.textContent)).toEqual(["minh-le", "lan-tran"]);
    expect(screen.getByTestId("overview-quota-pool").textContent).toBe("env:CLAUDE_CODE_OAUTH_TOKEN");
    expect(screen.getByTestId("overview-quota-left").dataset.left).toBe("15");

    const cleanup = screen.getByTestId("overview-cleanup-table");
    expect(within(cleanup).getAllByTestId("overview-cleanup-text").map((cell) => cell.dataset.kind)).toEqual([
      "personal",
      "staleUsage",
      "staleUsage",
      "pausedAgent",
    ]);
    expect(within(cleanup).getAllByTestId("overview-cleanup-text")[0]?.textContent).toBe("2 secret chưa gắn project");
    expect(within(cleanup).getByTestId("overview-cleanup-resume")).toBeTruthy();
    fireEvent.click(within(cleanup).getByTestId("overview-cleanup-personal"));
    expect(onOpen).toHaveBeenCalledWith("secrets");
  });
});
