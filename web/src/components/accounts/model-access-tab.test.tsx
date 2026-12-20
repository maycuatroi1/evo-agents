// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import { renderVi } from "@/test/render";

import { ModelAccessTab } from "./model-access-tab";
import type { ProviderAccount } from "./provider-queries";
import type { Account } from "./queries";

const api = vi.hoisted(() => ({ seen: [] as string[], keys: [] as unknown[] }));

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async (request) => {
        api.seen.push(new URL(request.url).pathname);
        if (request.url.endsWith("/v1/provider-accounts")) return Response.json(api.keys);
        if (request.url.endsWith("/v1/health")) return Response.json({ status: "ok", gateway: "on" });
        return Response.json([]);
      },
    }),
}));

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

function account(name: string, patch: Partial<Account> = {}): Account {
  return {
    name,
    env_var: "CLAUDE_CODE_OAUTH_TOKEN",
    provider: "claude",
    category: "model",
    auth: "token",
    projects: ["northwind"],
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
    last_usage_at: null,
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

const gateway = { provider: "glm", prefix: "glm", base_url_host: "api.z.ai", api_format: "openai", models: 3, status: "ok", reason: null } as const;

const KEY: ProviderAccount = {
  name: "glm-team",
  provider: "glm",
  provider_name: "GLM",
  alias: "glm",
  base_url: "https://api.z.ai/api/coding/paas/v4",
  api_format: "openai",
  models: ["glm-5.3", "glm-5.3-flash", "glm-4.6-air"],
  projects: ["northwind"],
  workers: [],
  weight: 1,
  priority: 0,
  paused_at: null,
  cooldown_until: null,
  cooldown_reason: null,
  last_leased_at: null,
  expires_at: null,
  state: "ready",
  created_at: "2026-10-01T00:00:00Z",
  updated_at: "2026-10-01T00:00:00Z",
};

const ACCOUNTS = [
  account("claude-busy", {
    held_by: [{ run_id: 4211, project: "northwind", state: "running" }],
    last_usage: { status: "allowed", windows: { five_hour: { utilization: 0.85 }, seven_day: { utilization: 0.4 } } },
    last_usage_at: iso(-0.1),
    runs_24h: 12,
    runs_7d: 64,
    cost_7d_usd: 41.5,
    projects: ["northwind", "lumen", "harbor"],
  }),
  account("claude-cool", { state: "cooling", cooldown_until: iso(0.05), cooldown_reason: "rate_limit" }),
  account("claude-idle", { last_usage: { status: "allowed", windows: { five_hour: { utilization: 0.3 } } }, last_usage_at: iso(-9) }),
  account("glm-team", { env_var: "gateway:glm-team", provider: "other", gateway, runs_7d: 5 }),
  account("lark-bot", { env_var: "LARK_APP_SECRET", provider: "lark", category: "service" }),
];

const noop = () => {};

function renderTab(accounts: Account[] = ACCOUNTS) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return renderVi(
    <QueryClientProvider client={client}>
      <ModelAccessTab
        accounts={accounts}
        now={NOW}
        onCatalog={noop}
        onAddClaude={noop}
        onEdit={noop}
        onPause={noop}
        onRenew={noop}
        onKey={noop}
        onDelete={noop}
      />
    </QueryClientProvider>,
  );
}

const rowOf = (name: string) => screen.getByText(name, { selector: "[data-testid='access-name']" }).closest("tr") as HTMLElement;

beforeEach(() => {
  api.seen = [];
  api.keys = [KEY];
});

describe("Model access", () => {
  it("keeps one table of Claude subscriptions and one of provider keys, one row per account, without services", () => {
    renderTab();
    const claude = within(screen.getByTestId("access-claude-table"));
    const keys = within(screen.getByTestId("access-keys-table"));
    expect(claude.getAllByTestId("access-name").map((link) => link.textContent)).toEqual(["claude-busy", "claude-cool", "claude-idle"]);
    expect(keys.getAllByTestId("access-name").map((link) => link.textContent)).toEqual(["glm-team"]);
    expect(screen.queryByText("lark-bot")).toBeNull();
    expect(claude.getByText("claude-busy")).toHaveAttribute("href", "/credentials/claude-busy");
  });

  it("shows In use with its run, Cooling with its time, and nothing for Ready", () => {
    renderTab();
    const busy = within(rowOf("claude-busy")).getByTestId("access-use");
    expect(busy).toHaveAttribute("data-use", "inUse");
    expect(busy).toHaveTextContent("Đang dùng");
    expect(within(busy).getByRole("link")).toHaveAttribute("href", "/p/northwind/runs/4211");
    expect(within(rowOf("claude-cool")).getByTestId("access-use")).toHaveAttribute("data-use", "cooling");
    const ready = within(rowOf("claude-idle")).getByTestId("access-use");
    expect(ready).toHaveAttribute("data-use", "ready");
    expect(ready).toHaveClass("sr-only");
  });

  it("draws the session and weekly quota as bars, and marks usage older than 7 days stale instead of 0%", () => {
    renderTab();
    const busy = within(rowOf("claude-busy")).getAllByTestId("access-quota");
    expect(busy.map((bar) => bar.dataset.percent)).toEqual(["85", "40"]);
    expect(within(rowOf("claude-busy")).getAllByRole("progressbar")).toHaveLength(2);
    const idle = within(rowOf("claude-idle"));
    expect(idle.queryByTestId("access-quota")).toBeNull();
    expect(idle.getAllByTestId("access-quota-stale")).toHaveLength(2);
    expect(idle.queryByText(/0%/)).toBeNull();
  });

  it("right-aligns runs and cost with tabular figures and keeps projects compact", () => {
    renderTab();
    const row = within(rowOf("claude-busy"));
    for (const id of ["access-runs-24h", "access-runs-7d", "access-cost"]) {
      expect(row.getByTestId(id).closest("td")).toHaveClass("text-right", "tabular-nums");
    }
    expect(row.getByTestId("access-runs-24h")).toHaveTextContent("12");
    expect(row.getByTestId("access-runs-7d")).toHaveTextContent("64");
    const projects = row.getByTestId("access-projects");
    expect(within(projects).getAllByText(/^(harbor|lumen)$/)).toHaveLength(2);
    expect(projects).toHaveTextContent("+1");
  });

  it("opens a key's models in a drawer with a search, the runtimes written once, and asks for no runnable models", async () => {
    renderTab();
    fireEvent.click(await screen.findByTestId("access-models-open"));
    const drawer = within(await screen.findByTestId("access-models-drawer"));
    expect(drawer.getAllByTestId("access-model").map((item) => item.textContent)).toEqual(["glm/glm-5.3", "glm/glm-5.3-flash", "glm/glm-4.6-air"]);
    expect(drawer.getAllByTestId("access-models-runtimes")).toHaveLength(1);
    expect(drawer.getByTestId("access-models-runtimes")).toHaveTextContent("Claude Code");
    fireEvent.change(drawer.getByRole("searchbox"), { target: { value: "flash" } });
    await waitFor(() => expect(drawer.getAllByTestId("access-model").map((item) => item.textContent)).toEqual(["glm/glm-5.3-flash"]));
    expect(api.seen).toContain("/v1/provider-accounts");
    expect(api.seen.some((path) => path.includes("runnable-models"))).toBe(false);
  });
});
