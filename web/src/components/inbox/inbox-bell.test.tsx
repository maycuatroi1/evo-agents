// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import { renderVi } from "@/test/render";

import { InboxBell } from "./inbox-bell";

const api = vi.hoisted(() => ({ count: {} as Record<string, number> }));

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async () => Response.json(api.count),
    }),
}));

vi.mock("next/navigation", () => ({ usePathname: () => "/p/demo/runs" }));

function show(count: Record<string, number>) {
  api.count = { unread: 0, open_decisions: 0, open_proposals: 0, open_items: 0, needs_you: 0, needs_you_unread: 0, waits: 0, ...count };
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return renderVi(
    <QueryClientProvider client={client}>
      <InboxBell />
    </QueryClientProvider>,
  );
}

describe("the inbox bell label", () => {
  it("says needs_you first and the unread notifications after", async () => {
    show({ unread: 4, open_decisions: 1, open_proposals: 1, needs_you: 5, needs_you_unread: 2 });
    const bell = await screen.findByTestId("inbox-bell");
    await waitFor(() => expect(bell).toHaveAttribute("aria-label", "Inbox: 5 việc chờ bạn, 4 thông báo chưa đọc"));
    expect(bell).toHaveAttribute("title", "Inbox: 5 việc chờ bạn, 4 thông báo chưa đọc");
  });

  it("still says what waits when no decision is open but board items are", async () => {
    show({ unread: 0, open_decisions: 0, needs_you: 3, open_items: 3, needs_you_unread: 3 });
    const bell = await screen.findByTestId("inbox-bell");
    await waitFor(() => expect(bell).toHaveAttribute("aria-label", "Inbox: 3 việc chờ bạn, không có thông báo chưa đọc"));
    expect(screen.getByTestId("inbox-bell-count")).toHaveTextContent("3");
  });

  it("says nothing waits at zero", async () => {
    show({ unread: 2 });
    const bell = await screen.findByTestId("inbox-bell");
    await waitFor(() => expect(bell).toHaveAttribute("aria-label", "Inbox: không có việc nào chờ bạn, 2 thông báo chưa đọc"));
  });
});
