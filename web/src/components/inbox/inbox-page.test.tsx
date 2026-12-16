// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import { renderVi } from "@/test/render";

import { InboxCounts } from "./inbox-counts";
import { InboxList } from "./inbox-page";
import type { InboxFilters } from "./model";
import type { Notification, NotificationCount, NotificationList } from "./queries";

vi.mock("@/lib/api/browser", () => ({
  browserApi: () => createApiClient({ baseUrl: "http://hub.test", fetch: async () => Response.json({ detail: "not found" }, { status: 404 }) }),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/inbox",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));

const waitingItem = (id: number) =>
  ({
    id,
    kind: "notice",
    notice_kind: "goal_overdue",
    title: `Waiting ${id}`,
    body: "",
    project: "demo",
    run_id: null,
    decision_id: null,
    proposal_id: null,
    item_state: "open",
    link: null,
    read_at: null,
    created_at: "2026-10-19T03:00:00Z",
    details: null,
  }) as unknown as Notification;

const FILTERS: InboxFilters = { kind: null, project: null, unread: false, q: "", run: null, handler: null, page: 1, decision: null, proposal: null };

function show(needsYou: number | null, shown: number, filters = FILTERS) {
  const page = {
    notifications: Array.from({ length: shown }, (_, index) => waitingItem(index + 1)),
    total: 120,
    limit: 50,
    offset: 0,
  } as unknown as NotificationList;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return renderVi(
    <QueryClientProvider client={client}>
    <InboxList
      page={page}
      needsYou={needsYou}
      filters={filters}
      stale={false}
      selected={null}
      selectedProposal={null}
      reading={null}
      onReadMany={vi.fn()}
      onOnlyRun={vi.fn()}
      decisionHref={(id) => `/inbox?decision=${id}` as never}
      proposalHref={(id) => `/inbox?proposal=${id}` as never}
      onOpenDecision={vi.fn()}
      onOpenProposal={vi.fn()}
      onRead={vi.fn()}
      onUnread={vi.fn()}
      onClear={vi.fn()}
      onPage={vi.fn()}
    />
    </QueryClientProvider>,
  );
}

describe("the Waiting group of the Inbox", () => {
  it("shows the server's needs_you, not the rows of the page, and says the rest follow", () => {
    show(75, 50);
    const group = screen.getByTestId("inbox-waiting");
    expect(group).toHaveTextContent("75");
    expect(screen.getByTestId("inbox-waiting-more")).toHaveTextContent("Trang này hiện 50 trên 75");
  });

  it("has no note when the page holds every waiting item", () => {
    show(3, 3);
    expect(screen.getByTestId("inbox-waiting")).toHaveTextContent("3");
    expect(screen.queryByTestId("inbox-waiting-more")).toBeNull();
  });

  it("counts the rows of the page under a filter", () => {
    show(75, 4, { ...FILTERS, project: "demo" });
    expect(screen.getByTestId("inbox-waiting")).toHaveTextContent("4");
    expect(screen.queryByTestId("inbox-waiting-more")).toBeNull();
  });
});

describe("the counts in the Inbox's header", () => {
  it("links each count of what waits to the kind filter that lists it", () => {
    const counts = { unread: 3, open_decisions: 2, open_proposals: 0, open_items: 74, needs_you: 76, needs_you_unread: 3, waits: 0 };
    renderVi(<InboxCounts counts={counts as NotificationCount} />);
    expect(screen.getByTestId("inbox-open-items")).toHaveAttribute("href", "/inbox?kind=item");
    expect(screen.getByTestId("inbox-open-items")).toHaveTextContent("74 việc chờ bạn quyết định");
    expect(screen.getByTestId("inbox-open-count")).toHaveAttribute("href", "/inbox?kind=decision");
    expect(screen.queryByTestId("inbox-open-proposals")).toBeNull();
    expect(screen.getByTestId("inbox-unread-count")).not.toHaveAttribute("href");
  });
});
