// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import { renderVi } from "@/test/render";

import { budgetUse, type CredentialShare, extendedEnd, shareSpent, shareStatus } from "./model";
import { SharesSection } from "./shares-section";

const api = vi.hoisted(() => ({ seen: [] as { url: string; method: string; body: unknown }[] }));

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async (request) => {
        if (request.url.endsWith("/v1/auth/web/csrf")) return Response.json({ csrf: "csrf-1", header: "X-Evo-CSRF" });
        const body = await request.clone().json();
        api.seen.push({ url: request.url, method: request.method, body });
        return Response.json({ ...SHARE, expires_at: body.expires_at });
      },
    }),
}));

beforeEach(() => {
  api.seen = [];
});

const NOW = Date.parse("2026-10-22T04:00:00Z");

const SHARE: CredentialShare = {
  id: 5,
  secret: "claude-main",
  credential: "subscription",
  grantee_kind: "user",
  grantee: "lan-tran",
  projects: ["demo"],
  level: null,
  budget_usd: 50,
  usage_ceiling_pct: null,
  max_running: null,
  expires_at: "2026-10-25T00:00:00Z",
  terms_ack_at: null,
  created_by: "minh-le",
  created_at: "2026-10-20T00:00:00Z",
  revoked_at: null,
  revoked_by: null,
};

const COSTS = [
  { principal: "minh-le", cost_month_usd: 3 },
  { principal: "lan-tran", cost_month_usd: 12.5 },
  { principal: "an-vo", cost_month_usd: 7.5 },
];

describe("the state of a share", () => {
  it("is active, ends soon within 7 days, and ended once its end has passed", () => {
    expect(shareStatus({ expires_at: null }, NOW)).toBe("active");
    expect(shareStatus({ expires_at: "2026-12-01T00:00:00Z" }, NOW)).toBe("active");
    expect(shareStatus(SHARE, NOW)).toBe("endsSoon");
    expect(shareStatus({ expires_at: "2026-10-22T00:00:00Z" }, NOW)).toBe("ended");
  });

  it("is extended by 30 days from its end, or from today once it has ended", () => {
    expect(extendedEnd(SHARE, NOW)).toBe("2026-11-24T00:00:00Z");
    expect(extendedEnd({ expires_at: "2026-10-01T00:00:00Z" }, NOW)).toBe("2026-11-21T00:00:00Z");
  });

  it("counts the grantee's month cost against its budget, every other member's for a unit or everyone", () => {
    expect(shareSpent(SHARE, COSTS, "minh-le")).toBe(12.5);
    expect(shareSpent({ grantee_kind: "all", grantee: null }, COSTS, "minh-le")).toBe(20);
    expect(budgetUse(SHARE, 12.5)).toEqual({ spent: 12.5, budget: 50, percent: 25 });
    expect(budgetUse({ budget_usd: null }, 12.5)).toBeNull();
  });
});

describe("a share lent by you", () => {
  function renderSection(shares: CredentialShare[], onChanged = vi.fn(() => Promise.resolve())) {
    renderVi(
      <QueryClientProvider client={new QueryClient()}>
        <SharesSection targets={[]} shares={shares} onChanged={onChanged} spentOf={() => 12.5} now={NOW} testId="account-shares" />
      </QueryClientProvider>,
    );
    return onChanged;
  }

  it("shows its state and how much of its budget is used", () => {
    renderSection([SHARE, { ...SHARE, id: 6, expires_at: "2026-10-01T00:00:00Z" }, { ...SHARE, id: 7, expires_at: null }]);
    const rows = screen.getAllByTestId("share-row");
    expect(within(rows[0]!).getByTestId("share-ends-soon").textContent).toBe("Sắp hết hạn");
    expect(within(rows[1]!).getByTestId("share-status").dataset.status).toBe("ended");
    expect(within(rows[1]!).getByTestId("share-status").textContent).toBe("Đã hết hạn");
    expect(within(rows[2]!).getByTestId("share-status").textContent).toBe("Đang hiệu lực");
    expect(within(rows[0]!).getByTestId("share-budget-used").textContent).toMatch(/^Đã dùng .*12,50.* trên .*50.* tháng này \(25%\)$/);
    expect(within(rows[2]!).queryByTestId("share-extend")).toBeNull();
  });

  it("extends a share by 30 days through PATCH /v1/shares/{id}", async () => {
    const onChanged = renderSection([SHARE]);
    fireEvent.click(screen.getByTestId("share-extend"));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(api.seen).toHaveLength(1);
    expect(api.seen[0]).toMatchObject({ url: "http://hub.test/v1/shares/5", method: "PATCH" });
    expect(api.seen[0]!.body).toEqual({ expires_at: expect.stringMatching(/^\d{4}-\d{2}-\d{2}T00:00:00Z$/) });
  });
});
