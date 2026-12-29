// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import type { ThreadWait } from "@/lib/chat-queries";
import { renderVi } from "@/test/render";

import { DISMISSED_WAITS_KEY, ThreadWaits } from "./thread-waits";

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

afterEach(() => window.localStorage.clear());

describe("ThreadWaits", () => {
  it("shows nothing for a thread that waits on nothing", async () => {
    show([]);
    await vi.waitFor(() => expect(served.calls).toBeGreaterThan(0));
    expect(screen.queryByTestId("thread-waits")).toBeNull();
  });

  it("pins only the first wait the hub serves, with its reason, state, link to GitHub and the jobs done", async () => {
    show([
      wait({ repo: "maycuatroi1/evo-agents", run_number: 77, url: "https://github.com/maycuatroi1/evo-agents/actions/runs/77", jobs_done: 2, jobs_total: 5 }),
      wait({ decision_id: 2, kind: "pull_request", reason: "Checks of the PR", repo: "maycuatroi1/evo-agents", number: 41, url: "https://github.com/maycuatroi1/evo-agents/pull/41", state: "failed", ended_at: "2026-12-29T08:30:00Z" }),
    ]);
    const items = await screen.findAllByTestId("thread-wait");
    expect(items).toHaveLength(1);
    expect(items[0]).toHaveAttribute("data-state", "waiting");
    expect(within(items[0]).getByTestId("thread-wait-state")).toHaveTextContent("Đang chờ");
    expect(items[0]).toHaveTextContent("Deploy of the hub");
    expect(items[0]).toHaveTextContent("2/5 job");
    expect(within(items[0]).getByTestId("thread-wait-link")).toHaveAttribute("href", "https://github.com/maycuatroi1/evo-agents/actions/runs/77");
    expect(screen.queryByText("Checks of the PR")).toBeNull();
  });

  it("names a failed wait with its PR link and end time", async () => {
    show([wait({ decision_id: 2, kind: "pull_request", reason: "Checks of the PR", repo: "maycuatroi1/evo-agents", number: 41, url: "https://github.com/maycuatroi1/evo-agents/pull/41", state: "failed", ended_at: "2026-12-29T08:30:00Z" })]);
    const item = await screen.findByTestId("thread-wait");
    expect(within(item).getByTestId("thread-wait-state")).toHaveTextContent("Lỗi");
    expect(within(item).getByTestId("thread-wait-link")).toHaveAttribute("href", "https://github.com/maycuatroi1/evo-agents/pull/41");
    expect(item).toHaveTextContent("xong");
  });

  it.each([
    ["done", "Đã xong"],
    ["expired", "Hết hạn"],
    ["stopped", "Đã dừng"],
  ] as const)("names the settled state %s and leaves the job count out when the hub has not read the run", async (state, label) => {
    show([wait({ decision_id: 3, state, ended_at: "2026-12-29T08:10:00Z" })]);
    expect(await screen.findByTestId("thread-wait-state")).toHaveTextContent(label);
    expect(screen.queryByText(/job/)).toBeNull();
  });

  it("hides the card when its X is pressed and shows it again for a newer wait", async () => {
    const first = show([wait({ decision_id: 5 })]);
    fireEvent.click(await screen.findByRole("button", { name: "Ẩn đến lần chờ sau" }));
    expect(screen.queryByTestId("thread-waits")).toBeNull();
    expect(JSON.parse(window.localStorage.getItem(DISMISSED_WAITS_KEY) ?? "[]")).toEqual([5]);
    first.unmount();

    const again = show([wait({ decision_id: 5 })]);
    await vi.waitFor(() => expect(served.calls).toBeGreaterThan(0));
    expect(screen.queryByTestId("thread-waits")).toBeNull();
    again.unmount();

    show([wait({ decision_id: 6, reason: "Deploy again" }), wait({ decision_id: 5 })]);
    expect(await screen.findByTestId("thread-wait")).toHaveTextContent("Deploy again");
  });
});
