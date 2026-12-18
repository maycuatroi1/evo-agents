// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, screen, within } from "@testing-library/react";
import { beforeAll, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import { renderVi } from "@/test/render";

import { type Secret, secretKeys } from "./queries";
import { SecretsPage } from "./secrets-page";

vi.mock("@/lib/api/browser", () => ({
  browserApi: () => createApiClient({ baseUrl: "http://hub.test", fetch: async () => Response.json([]) }),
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

function secret(name: string, patch: Partial<Secret> = {}): Secret {
  return {
    name,
    kind: "env",
    env_var: "LARK_APP_SECRET",
    url_prefix: null,
    username: null,
    projects: ["northwind"],
    workers: [],
    pools: [],
    expires_at: null,
    created_at: iso(-30),
    updated_at: iso(-3),
    shares: [],
    ...patch,
  };
}

const share = (grantee_kind: "user" | "unit" | "all", grantee: string | null, revoked_at: string | null = null) => ({
  id: grantee === null ? 1 : grantee.length,
  secret: "lark-northwind-production-bot-secret",
  credential: "env" as const,
  grantee_kind,
  grantee,
  projects: ["northwind"],
  level: null,
  budget_usd: null,
  usage_ceiling_pct: null,
  max_running: null,
  expires_at: null,
  terms_ack_at: null,
  created_by: "owner",
  created_at: iso(-2),
  revoked_at,
  revoked_by: null,
});

const LONG = "lark-northwind-production-bot-secret";

const SECRETS = [
  secret(LONG, {
    workers: ["mac-mini"],
    pools: ["gpu"],
    shares: [share("user", "linh"), share("unit", "platform"), share("all", null, iso(-1))],
  }),
  secret("gitlab-lumen", {
    kind: "git",
    env_var: null,
    url_prefix: "https://gitlab.example.org/lumen",
    username: "oauth2",
    projects: ["lumen"],
    expires_at: iso(-1),
  }),
  secret("sentry-lumen", { env_var: "SENTRY_TOKEN", projects: ["lumen"], expires_at: iso(3) }),
  secret("claude-home", { env_var: "CLAUDE_CODE_OAUTH_TOKEN", projects: [] }),
  secret("notes-key", { env_var: "NOTES_KEY", projects: [], expires_at: iso(60) }),
];

function renderPage(hidden?: ReadonlySet<string>) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(secretKeys.list, SECRETS);
  return renderVi(
    <QueryClientProvider client={client}>
      <SecretsPage initialError={null} embedded now={NOW} hidden={hidden} actionsOf={(name) => <span data-testid="service-actions">{name}</span>} />
    </QueryClientProvider>,
  );
}

const groups = () => screen.getAllByTestId("secrets-group").map((group) => group.dataset.group);
const rowOf = (name: string) => screen.getByText(name, { selector: "[data-testid='secret-name']" }).closest("tr") as HTMLElement;
const names = () => screen.queryAllByTestId("secret-name").map((link) => link.textContent);

describe("the Secrets panel", () => {
  it("groups secrets by project, Personal last and collapsed", () => {
    renderPage();
    expect(groups()).toEqual(["lumen", "northwind", "personal"]);
    const personal = screen.getAllByTestId("secrets-group")[2];
    expect(within(personal).getByTestId("secrets-group-toggle")).toHaveAttribute("aria-expanded", "false");
    expect(names()).not.toContain("notes-key");
    fireEvent.click(within(personal).getByTestId("secrets-group-toggle"));
    expect(names()).toContain("notes-key");
  });

  it("writes full names linked to their credential page", () => {
    renderPage();
    const link = screen.getByText(LONG, { selector: "[data-testid='secret-name']" });
    expect(link).toHaveAttribute("href", `/credentials/${LONG}`);
    expect(link).not.toHaveClass("truncate");
  });

  it("names where each secret runs and whom it is shared with, never as pool=", () => {
    renderPage();
    const row = within(rowOf(LONG));
    expect(row.getByTestId("secret-runs-on")).toHaveTextContent("mac-mini");
    expect(row.getByTestId("secret-pool")).toHaveTextContent("gpu");
    expect(document.body.textContent).not.toContain("pool=");
    const shared = row.getByTestId("secret-shared-with");
    expect(shared).toHaveTextContent("linh");
    expect(shared).toHaveTextContent("platform");
    expect(shared).not.toHaveTextContent("Mọi người");
    expect(within(rowOf("sentry-lumen")).getByText("Chưa chia sẻ")).toBeInTheDocument();
  });

  it("gives each secret its own state and the time its value was written", () => {
    renderPage();
    expect(within(rowOf("gitlab-lumen")).getByTestId("secret-state")).toHaveAttribute("data-state", "expired");
    expect(within(rowOf("gitlab-lumen")).getByText("Đã hết hạn")).toBeInTheDocument();
    expect(within(rowOf("sentry-lumen")).getByTestId("secret-state")).toHaveAttribute("data-state", "endsSoon");
    expect(within(rowOf(LONG)).getByTestId("secret-state")).toHaveAttribute("data-state", "ready");
    expect(within(rowOf(LONG)).getByRole("time")).toBeInTheDocument();
  });

  it("filters by kind, by project and by Needs a value", () => {
    renderPage();
    fireEvent.click(screen.getByTestId("secrets-filter-kind-git"));
    expect(names()).toEqual(["gitlab-lumen"]);
    fireEvent.click(screen.getByTestId("secrets-filter-kind-all"));
    fireEvent.change(screen.getByTestId("secrets-filter-project"), { target: { value: "northwind" } });
    expect(names()).toEqual([LONG]);
    fireEvent.change(screen.getByTestId("secrets-filter-project"), { target: { value: "" } });
    fireEvent.click(screen.getByTestId("secrets-filter-needs-value"));
    expect(names()).toEqual(["gitlab-lumen", "sentry-lumen"]);
    fireEvent.click(screen.getByTestId("secrets-filter-kind-forge"));
    expect(screen.getByTestId("secrets-filter-none")).toBeInTheDocument();
  });

  it("leaves out the model accounts Model access shows, and carries a service's account actions", () => {
    renderPage(new Set(["claude-home"]));
    fireEvent.click(within(screen.getAllByTestId("secrets-group")[2]).getByTestId("secrets-group-toggle"));
    expect(names()).not.toContain("claude-home");
    expect(within(rowOf("sentry-lumen")).getByTestId("service-actions")).toHaveTextContent("sentry-lumen");
  });
});
