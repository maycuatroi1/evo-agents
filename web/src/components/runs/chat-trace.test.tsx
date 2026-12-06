// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import { renderVi } from "@/test/render";

import { ChatTrace } from "./chat-trace";

const page = vi.hoisted(() => ({ events: [] as unknown[], last_seq: 0 }));

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async (request) => {
        const url = new URL(request.url);
        if (url.pathname === "/v1/projects/demo/runs/21/events") return Response.json({ ...page, more: false });
        return Response.json({ error: "not_found", message: url.pathname }, { status: 404 });
      },
    }),
}));

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return renderVi(
    <QueryClientProvider client={client}>
      <ChatTrace project="demo" runId={21} active={false} />
    </QueryClientProvider>,
  );
}

describe("turn line trace", () => {
  it("says the log was pruned when the run counted events the hub no longer holds", async () => {
    page.events = [];
    page.last_seq = 40;
    show();
    expect(await screen.findByTestId("chat-trace-pruned")).toBeInTheDocument();
  });

  it("says there is no tool call yet for a run with no event", async () => {
    page.events = [];
    page.last_seq = 0;
    show();
    expect(await screen.findByTestId("chat-trace-empty")).toBeInTheDocument();
  });
});
