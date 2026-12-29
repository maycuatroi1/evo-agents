// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import type { ThreadWait } from "@/lib/chat-queries";
import { renderVi } from "@/test/render";

import { ThreadWaits } from "./thread-waits";

const served = vi.hoisted(() => ({ waits: [] as unknown[], calls: 0 }));

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async (request) => {
        const { pathname } = new URL(request.url);
        if (pathname === "/v1/chats/9/threads/4/waits") {
          served.calls += 1;
          return Response.json({ waits: served.waits });
        }
        throw new Error(`unexpected ${request.method} ${request.url}`);
      },
    }),
}));

const wait = (overrides: Partial<ThreadWait>): ThreadWait => ({
  decision_id: 1,
  run_id: 21,
  project: "evo-agents",
  reason: "Deploy of the hub",
  kind: "workflow_run",
  state: "waiting",
  started_at: "2026-12-29T08:00:00Z",
  until: "2026-12-29T09:00:00Z",
  ...overrides,
});

function show(waits: ThreadWait[]) {
  served.waits = waits;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return renderVi(
    <QueryClientProvider client={client}>
      <ThreadWaits chatId={9} root={4} lastSeq={1} />
    </QueryClientProvider>,
  );
}

describe("ThreadWaits", () => {
  it("shows nothing for a thread that waits on nothing", async () => {
    show([]);
    await vi.waitFor(() => expect(served.calls).toBeGreaterThan(0));
    expect(screen.queryByTestId("thread-waits")).toBeNull();
  });

  it("lists each wait with its reason, state, link to GitHub and the jobs done", async () => {
    show([
      wait({ repo: "maycuatroi1/evo-agents", run_number: 77, url: "https://github.com/maycuatroi1/evo-agents/actions/runs/77", jobs_done: 2, jobs_total: 5 }),
      wait({ decision_id: 2, kind: "pull_request", reason: "Checks of the PR", repo: "maycuatroi1/evo-agents", number: 41, url: "https://github.com/maycuatroi1/evo-agents/pull/41", state: "failed", ended_at: "2026-12-29T08:30:00Z" }),
    ]);
    const items = await screen.findAllByTestId("thread-wait");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveAttribute("data-state", "waiting");
    expect(within(items[0]).getByTestId("thread-wait-state")).toHaveTextContent("Đang chờ");
    expect(items[0]).toHaveTextContent("Deploy of the hub");
    expect(items[0]).toHaveTextContent("2/5 job");
    expect(within(items[0]).getByTestId("thread-wait-link")).toHaveAttribute("href", "https://github.com/maycuatroi1/evo-agents/actions/runs/77");
    expect(within(items[1]).getByTestId("thread-wait-state")).toHaveTextContent("Lỗi");
    expect(within(items[1]).getByTestId("thread-wait-link")).toHaveAttribute("href", "https://github.com/maycuatroi1/evo-agents/pull/41");
    expect(items[1]).toHaveTextContent("xong");
  });

  it("names each settled state and leaves the job count out when the hub has not read the run", async () => {
    show([
      wait({ decision_id: 3, state: "done", ended_at: "2026-12-29T08:10:00Z" }),
      wait({ decision_id: 4, state: "expired", ended_at: "2026-12-29T09:00:00Z" }),
      wait({ decision_id: 5, state: "stopped", ended_at: "2026-12-29T08:20:00Z" }),
    ]);
    const states = await screen.findAllByTestId("thread-wait-state");
    expect(states.map((node) => node.textContent)).toEqual(["Đã xong", "Hết hạn", "Đã dừng"]);
    expect(screen.queryByText(/job/)).toBeNull();
  });
});
