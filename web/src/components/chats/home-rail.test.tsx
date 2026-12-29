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
vi.mock("./new-chat-dialog", () => ({
  NewChatDialog: ({ defaultAgents, onCreated }: { defaultAgents?: string[]; onCreated: (chat: { id: number }) => void }) => (
    <div data-testid="new-chat-dialog" data-agents={(defaultAgents ?? []).join(",")}>
      <button type="button" onClick={() => onCreated({ id: 77 })}>
        create
      </button>
    </div>
  ),
}));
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

function setup(count: number, onOpen = vi.fn(), onNewTask = vi.fn()) {
  api.chats = Array.from({ length: count }, (_, index) => group(index + 1));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  renderVi(
    <QueryClientProvider client={client}>
      <HomeRail agents={[]} agent={AGENT as never} onPick={vi.fn()} task={null} onOpen={onOpen} onNewTask={onNewTask} />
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

describe("HomeRail new chat", () => {
  it("opens the dialog with the chosen agent and opens the chat it creates", async () => {
    const onOpen = vi.fn();
    const onNewTask = vi.fn();
    setup(1, onOpen, onNewTask);
    expect(screen.queryByTestId("new-chat-dialog")).toBeNull();
    await userEvent.click(screen.getByTestId("home-new-chat"));
    const dialog = await screen.findByTestId("new-chat-dialog");
    expect(dialog.getAttribute("data-agents")).toBe("lumen-lead");
    await userEvent.click(within(dialog).getByRole("button", { name: "create" }));
    expect(onOpen).toHaveBeenCalledWith(77);
    expect(onNewTask).not.toHaveBeenCalled();
  });

  it("keeps New task as the direct chat button", async () => {
    const onOpen = vi.fn();
    const onNewTask = vi.fn();
    setup(1, onOpen, onNewTask);
    await userEvent.click(screen.getByTestId("home-new-task"));
    expect(onNewTask).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("new-chat-dialog")).toBeNull();
  });
});
