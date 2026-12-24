// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { GROUPS_SHOWN } from "@/lib/home-rail";
import { renderVi } from "@/test/render";

import { HomeRail } from "./home-rail";

type Summary = components["schemas"]["ChatSummary"];

const api = vi.hoisted(() => ({ chats: [] as unknown[] }));

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/", useParams: () => ({}) }));
vi.mock("@/components/ui/sidebar", () => ({ useSidebar: () => ({ setOpenMobile: vi.fn() }) }));
vi.mock("./agent-picker", () => ({ AgentPicker: () => null }));
vi.mock("@/components/status/liveness", () => ({ useRunLiveness: () => null }));
vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async (request) => {
        if (new URL(request.url).pathname === "/v1/chats") return Response.json(api.chats);
        throw new Error(`unexpected ${request.method} ${request.url}`);
      },
    }),
}));

const AGENT = { handle: "lumen-lead", name: "Lumen lead", color: "#2563eb", icon_url: null };

function group(id: number): Summary {
  const at = Date.parse("2026-12-01T00:00:00Z") - id * 60_000;
  return {
    id,
    title: `Group ${id}`,
    created_by: "linh",
    created_at: new Date(at).toISOString(),
    last_message_at: new Date(at).toISOString(),
    last_seq: 1,
    unread: 0,
    people: ["linh"],
    agents: ["lumen-lead"],
    kind: "group",
    image_url: null,
    direct_agent: null,
    faces: [],
    last_message: null,
    work: null,
  } as Summary;
}

function setup(count: number) {
  api.chats = Array.from({ length: count }, (_, index) => group(index + 1));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  renderVi(
    <QueryClientProvider client={client}>
      <HomeRail agents={[]} agent={AGENT as never} onPick={vi.fn()} task={null} onOpen={vi.fn()} onNewTask={vi.fn()} />
    </QueryClientProvider>,
  );
}

describe("HomeRail group chats", () => {
  it("shows every group chat after the more button, newest first", async () => {
    const total = GROUPS_SHOWN + 4;
    setup(total);
    const section = await screen.findByTestId("home-rail-groups");
    expect(within(section).getAllByRole("link")).toHaveLength(GROUPS_SHOWN);
    await userEvent.click(within(section).getByTestId("home-rail-more-groups"));
    const links = within(screen.getByTestId("home-rail-groups")).getAllByRole("link");
    expect(links).toHaveLength(total);
    expect(links[0].textContent).toContain("Group 1");
    expect(links[total - 1].textContent).toContain(`Group ${total}`);
    expect(screen.queryByTestId("home-rail-more-groups")).toBeNull();
  });

  it("offers no more button when the groups fit the first page", async () => {
    setup(GROUPS_SHOWN);
    const section = await screen.findByTestId("home-rail-groups");
    expect(within(section).getAllByRole("link")).toHaveLength(GROUPS_SHOWN);
    expect(screen.queryByTestId("home-rail-more-groups")).toBeNull();
  });
});
