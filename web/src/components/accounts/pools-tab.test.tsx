// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import { queryKeys } from "@/lib/queries";
import { renderVi } from "@/test/render";

import {
  type AccountPool,
  accountPoolKeys,
  type PoolAccount,
} from "./account-pools-queries";
import {
  policyBody,
  policyFormOf,
  policyProblems,
  poolAccountState,
  poolList,
  weeklyLeft,
} from "./pools-model";
import { PoolsTab } from "./pools-tab";
import { accountKeys } from "./queries";

const api = vi.hoisted(() => ({
  seen: [] as { url: string; method: string; body: unknown }[],
  answer: null as null | ((request: Request) => Response),
}));

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async (request) => {
        if (request.url.endsWith("/v1/auth/web/csrf"))
          return Response.json({ csrf: "csrf-1", header: "X-Evo-CSRF" });
        const body =
          request.method === "GET" ? null : await request.clone().json();
        api.seen.push({ url: request.url, method: request.method, body });
        return api.answer ? api.answer(request) : Response.json([]);
      },
    }),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/credentials",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));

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

beforeEach(() => {
  api.seen = [];
  api.answer = null;
});

const NOW = Date.parse("2026-12-01T00:00:00Z");

function member(name: string, patch: Partial<PoolAccount> = {}): PoolAccount {
  return {
    id: name.length,
    name,
    kind: "env",
    env_var: "CLAUDE_CODE_OAUTH_TOKEN",
    provider: "claude",
    category: "model",
    owner: "minh",
    agent: null,
    weight: 1,
    priority: 0,
    paused: false,
    cooldown_until: null,
    expires_at: null,
    added_by: "minh",
    added_at: "2026-11-01T00:00:00Z",
    last_usage: null,
    ...patch,
  };
}

function pool(name: string, patch: Partial<AccountPool> = {}): AccountPool {
  return {
    id: 7,
    project: "alpha",
    name,
    strategy: "round-robin",
    hard_reserve_pct: 10,
    five_hour_ceiling_pct: 90,
    cooldown_seconds: 3600,
    failover: true,
    max_failovers: 3,
    is_default: false,
    owner: null,
    agent: null,
    created_by: "minh",
    created_at: "2026-11-01T00:00:00Z",
    accounts: [],
    agents: [],
    ...patch,
  };
}

const TEAM = pool("team-claude", {
  accounts: [
    member("claude-a", {
      weight: 3,
      priority: 2,
      last_usage: {
        status: "allowed",
        windows: {
          seven_day: { utilization: 0.4, resets_at: "2099-12-05T00:00:00Z" },
        },
      },
    }),
    member("claude-b", { id: 99, paused: true }),
  ],
  agents: ["builder"],
});
const AGENT = pool("@reviewer", { id: -3, agent: "reviewer" });

describe("the list of pools", () => {
  it("counts pools, counts the projects without one apart, and adds a Default pool the viewer lacks", () => {
    const list = poolList(
      [
        { project: "alpha", pools: [AGENT, TEAM] },
        { project: "beta", pools: [] },
        { project: "gamma", pools: undefined },
      ],
      "minh",
    );
    expect(list.count).toBe(2);
    expect(list.bare).toEqual(["beta"]);
    expect(
      list.rows.map((row) => [
        row.project,
        row.pool.name,
        row.kind,
        row.placeholder,
      ]),
    ).toEqual([
      ["alpha", "default:minh", "default", true],
      ["alpha", "team-claude", "shared", false],
      ["alpha", "@reviewer", "agent", false],
      ["beta", "default:minh", "default", true],
    ]);
  });

  it("keeps the viewer's real Default pool and adds no other", () => {
    const own = pool("default:minh", { is_default: true, owner: "minh" });
    const list = poolList([{ project: "alpha", pools: [own] }], "minh");
    expect(list.rows.map((row) => row.placeholder)).toEqual([false]);
    expect(list.count).toBe(1);
  });
});

describe("the policy form of a pool", () => {
  it("sends only what changed, reserve and ceiling only with quota pacing", () => {
    const form = policyFormOf(TEAM);
    expect(policyBody(form, TEAM)).toBeNull();
    expect(
      policyBody({ ...form, cooldownMinutes: "30", reservePct: "20" }, TEAM),
    ).toEqual({ cooldown_seconds: 1800 });
    expect(
      policyBody({ ...form, strategy: "quota-pacing", reservePct: "20" }, TEAM),
    ).toEqual({ strategy: "quota-pacing", hard_reserve_pct: 20 });
    expect(
      policyBody({ ...form, failover: false, maxFailovers: "x" }, TEAM),
    ).toEqual({ failover: false });
  });

  it("refuses numbers out of range", () => {
    const form = policyFormOf(TEAM);
    expect(
      policyProblems({ ...form, cooldownMinutes: "0", maxFailovers: "21" }),
    ).toEqual(["cooldownMinutes", "maxFailovers"]);
    expect(
      policyProblems({ ...form, strategy: "quota-pacing", ceilingPct: "101" }),
    ).toEqual(["ceilingPct"]);
    expect(policyBody({ ...form, cooldownMinutes: "0" }, TEAM)).toBeNull();
  });

  it("reads each account's state and weekly quota left", () => {
    const [used, paused] = TEAM.accounts;
    expect(poolAccountState(used!, NOW)).toBe("ready");
    expect(poolAccountState(paused!, NOW)).toBe("paused");
    expect(
      poolAccountState(
        member("old", { expires_at: "2026-11-30T00:00:00Z" }),
        NOW,
      ),
    ).toBe("ended");
    expect(
      poolAccountState(
        member("hot", { cooldown_until: "2026-12-01T01:00:00Z" }),
        NOW,
      ),
    ).toBe("cooling");
    expect(weeklyLeft(used!, NOW)).toBe(60);
    expect(weeklyLeft(paused!, NOW)).toBeNull();
  });
});

function renderTab() {
  const client = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false } },
  });
  client.setQueryData(queryKeys.whoami, {
    login: "minh",
    grants: [
      { project: "alpha", role: "writer" },
      { project: "beta", role: "writer" },
    ],
  });
  client.setQueryData(accountPoolKeys.of("alpha"), [TEAM, AGENT]);
  client.setQueryData(accountPoolKeys.of("beta"), []);
  client.setQueryData(accountKeys.policies, []);
  renderVi(
    <QueryClientProvider client={client}>
      <PoolsTab accounts={[]} />
    </QueryClientProvider>,
  );
}

describe("the Pools tab", () => {
  it("lists the pools by project with the count and the projects without a pool", () => {
    renderTab();
    expect(screen.getByTestId("pools-count").textContent).toBe("2 pool");
    expect(screen.getByTestId("pools-bare").textContent).toBe(
      "1 dự án chưa có pool",
    );
    const alpha = screen
      .getAllByTestId("pools-project")
      .find((item) => item.dataset.project === "alpha")!;
    expect(
      within(alpha)
        .getAllByTestId("pool-row")
        .map((row) => row.dataset.kind),
    ).toEqual(["default", "shared", "agent"]);
    expect(within(alpha).getAllByTestId("pool-row")[0]!.textContent).toContain(
      "Pool mặc định",
    );
  });

  it("opens a pool's page with its accounts, its agents, and a policy form that sends a PATCH", async () => {
    api.answer = (request) =>
      Response.json(
        request.method === "PATCH"
          ? { ...TEAM, cooldown_seconds: 1800 }
          : [TEAM, AGENT],
      );
    renderTab();
    fireEvent.click(
      screen
        .getAllByTestId("pool-row")
        .find((row) => row.dataset.pool === "team-claude")!,
    );
    const page = screen.getByTestId("pool-page");
    const rows = within(page).getAllByTestId("pool-account-row");
    expect(rows.map((row) => row.dataset.account)).toEqual([
      "claude-a",
      "claude-b",
    ]);
    expect(
      within(rows[0]!)
        .getAllByRole("cell")
        .map((cell) => cell.textContent),
    ).toEqual(["claude-a", "3", "2", "Sẵn sàng", "60%"]);
    expect(within(rows[1]!).getByTestId("pool-account-state").textContent).toBe(
      "Tạm dừng",
    );
    expect(within(page).getByTestId("pool-agents").textContent).toBe(
      "@builder",
    );
    expect(within(page).queryByTestId("pool-policy-reservePct")).toBeNull();
    fireEvent.change(within(page).getByTestId("pool-policy-strategy"), {
      target: { value: "quota-pacing" },
    });
    expect(within(page).getByTestId("pool-policy-reservePct")).toBeTruthy();
    fireEvent.change(within(page).getByTestId("pool-policy-strategy"), {
      target: { value: "round-robin" },
    });
    fireEvent.change(within(page).getByTestId("pool-policy-cooldownMinutes"), {
      target: { value: "30" },
    });
    fireEvent.click(within(page).getByTestId("pool-policy-save"));
    await waitFor(() =>
      expect(api.seen.some((call) => call.method === "PATCH")).toBe(true),
    );
    const patch = api.seen.find((call) => call.method === "PATCH")!;
    expect(patch.url).toBe(
      "http://hub.test/v1/projects/alpha/account-pools/team-claude",
    );
    expect(patch.body).toEqual({ cooldown_seconds: 1800 });
    fireEvent.click(screen.getByTestId("pool-page-back"));
    expect(screen.getByTestId("pools-tab")).toBeTruthy();
  });

  it("keeps an agent's own pool read-only", () => {
    renderTab();
    fireEvent.click(
      screen
        .getAllByTestId("pool-row")
        .find((row) => row.dataset.kind === "agent")!,
    );
    expect(
      (screen.getByTestId("pool-policy-strategy") as HTMLSelectElement)
        .disabled,
    ).toBe(true);
    expect(screen.queryByTestId("pool-policy-save")).toBeNull();
  });

  it("runs an access check and shows each step of the resolver", async () => {
    api.answer = () =>
      Response.json({
        project: "alpha",
        env_var: "CLAUDE_CODE_OAUTH_TOKEN",
        agent: "builder",
        worker: null,
        account: "claude-a",
        how: "pool",
        reason: "the agent's pool had a ready account",
        waits_until: null,
        steps: [
          {
            step: "manual",
            result: "skipped",
            reason: "no hand pick",
            accounts: [],
          },
          {
            step: "agent_pool",
            result: "used",
            reason: "team-claude",
            accounts: [
              { name: "claude-a", state: "ready", cooling_until: null },
            ],
          },
          {
            step: "default_pool",
            result: "not_reached",
            reason: "",
            accounts: [],
          },
        ],
      });
    renderTab();
    const block = screen.getByTestId("access-check");
    fireEvent.change(within(block).getByTestId("access-check-agent"), {
      target: { value: "@builder" },
    });
    fireEvent.click(within(block).getByTestId("access-check-run"));
    const result = await screen.findByTestId("access-check-result");
    const post = api.seen.find((call) => call.method === "POST")!;
    expect(post.url).toBe("http://hub.test/v1/projects/alpha/access-check");
    expect(post.body).toEqual({
      env_var: "CLAUDE_CODE_OAUTH_TOKEN",
      agent: "builder",
    });
    expect(
      within(result).getByTestId("access-check-account").textContent,
    ).toContain("claude-a");
    expect(
      within(result)
        .getAllByTestId("access-check-step")
        .map((step) => [step.dataset.step, step.dataset.result]),
    ).toEqual([
      ["manual", "skipped"],
      ["agent_pool", "used"],
      ["default_pool", "not_reached"],
    ]);
  });
});
