// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { InboxBell } from "@/components/inbox/inbox-bell";
import { SidebarProvider } from "@/components/ui/sidebar";
import { TooltipProvider } from "@/components/ui/tooltip";
import { createApiClient } from "@/lib/api/client";
import { queryKeys } from "@/lib/queries";
import { machine, machines } from "@/test/fixtures/machines";
import { renderVi } from "@/test/render";

import { AppSidebar } from "./app-sidebar";
import type { NavGroup } from "./nav";
import { SectionTabs } from "./section-tabs";

type Answers = Record<string, unknown>;

const api = vi.hoisted(() => ({ answers: {} as Record<string, unknown>, fail: new Set<string>() }));
const nav = vi.hoisted(() => ({ pathname: "/p/demo/runs", project: "demo" as string | undefined }));

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async (request) => {
        const path = new URL(request.url).pathname;
        if (api.fail.has(path)) return Response.json({ detail: "boom" }, { status: 500 });
        if (!(path in api.answers)) return Response.json({ detail: "not found" }, { status: 404 });
        return Response.json(api.answers[path]);
      },
    }),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => nav.pathname,
  useParams: () => (nav.project ? { project: nav.project } : {}),
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));

const COUNTS = {
  queued: 1,
  leased: 0,
  running: 1,
  interactive: 0,
  verifying: 0,
  waiting: 1,
  review: 0,
  parked: 0,
  done: 12,
  failed: 2,
  lost: 1,
  cancelled: 0,
};


function baseAnswers(): Answers {
  return {
    "/v1/auth/whoami": { login: "octo", admin: false, grants: [{ project: "demo" }] },
    "/v1/projects": [{ name: "demo", role: "writer", max_level: "internal" }],
    "/v1/me/notifications/count": { unread: 4, open_decisions: 1, open_proposals: 1, needs_you: 2, needs_you_unread: 2, waits: 1 },
    "/v1/projects/demo/runs": { runs: [], total: 3, counts: COUNTS, limit: 200, offset: 0 },
    "/v1/machines": machines([
      machine({ key: "a", slots: { held: 1, total: 4 }, states: ["busy"] }),
      machine({ key: "b" }),
    ]),
  };
}

let client: QueryClient;

function setup({ openGroups, folded = false }: { openGroups?: NavGroup[]; folded?: boolean } = {}) {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return renderVi(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <SidebarProvider defaultOpen={!folded}>
          <AppSidebar openGroups={openGroups} />
          <InboxBell />
          <SectionTabs />
        </SidebarProvider>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.answers = baseAnswers();
  api.fail = new Set();
  nav.pathname = "/p/demo/runs";
  nav.project = "demo";
  window.localStorage.clear();
  document.cookie = "hub_nav_groups=; path=/; max-age=0";
  window.matchMedia ??= ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

describe("AppSidebar", () => {
  it("lists Home and Inbox, then the project's role menu, without the pages a writer does not run", async () => {
    setup();
    const navigation = screen.getByRole("navigation", { name: "Điều hướng chính" });
    const links = within(navigation).getAllByRole("link", { hidden: true });
    expect(links.map((link) => link.getAttribute("data-testid"))).toEqual([
      "nav-home",
      "nav-inbox",
      "nav-overview",
      "nav-goals",
      "nav-work",
      "nav-mergeQueue",
      "nav-releases",
      "nav-knowledge",
      "nav-agents",
      "nav-plugins",
    ]);
    expect(screen.getByTestId("nav-home")).toHaveAttribute("href", "/");
    expect(screen.getByTestId("nav-work")).toHaveAttribute("href", "/p/demo/plans");
    expect(screen.getByTestId("nav-knowledge")).toHaveAttribute("href", "/p/demo/kg");
    expect(screen.getByTestId("nav-agents")).toHaveAttribute("href", "/p/demo/systems");
    expect(screen.queryByTestId("nav-admin")).toBeNull();
    expect(screen.queryByTestId("nav-projectSettings")).toBeNull();
    expect(screen.getByTestId("nav-work")).toHaveAttribute("aria-current", "page");
    expect(screen.getByTestId("nav-work")).toHaveAttribute("data-active", "true");
    expect(screen.getByTestId("nav-goals")).not.toHaveAttribute("aria-current");
  });

  it("shows Project settings to the project's admins and Administration to hub admins", async () => {
    api.answers["/v1/projects"] = [{ name: "demo", role: "admin", max_level: "internal" }];
    const first = setup();
    expect(await screen.findByTestId("nav-projectSettings")).toHaveAttribute("href", "/p/demo/settings");
    expect(screen.queryByTestId("nav-admin")).toBeNull();
    first.unmount();
    api.answers["/v1/projects"] = [{ name: "demo", role: "reader", max_level: "internal" }];
    api.answers["/v1/auth/whoami"] = { login: "octo", admin: true, grants: [{ project: "demo" }] };
    setup();
    expect(await screen.findByTestId("nav-admin")).toHaveAttribute("href", "/admin");
    expect(screen.getByTestId("nav-projectSettings")).toBeInTheDocument();
  });

  it("opens Delivery by default and keeps a closed fold in a cookie, for the next page the server renders", async () => {
    const user = userEvent.setup();
    setup();
    const navigation = screen.getByRole("navigation", { name: "Điều hướng chính" });
    expect(within(navigation).getAllByRole("button").map((fold) => [fold.getAttribute("data-testid"), fold.textContent, fold.getAttribute("aria-expanded")])).toEqual([
      ["nav-group-delivery", "Bàn giao", "true"],
    ]);
    expect(screen.getByTestId("nav-releases")).toBeVisible();
    await user.click(screen.getByTestId("nav-group-delivery"));
    expect(screen.getByTestId("nav-releases")).not.toBeVisible();
    expect(document.cookie).toContain("hub_nav_groups=-delivery");
    await user.click(screen.getByTestId("nav-group-delivery"));
    expect(screen.getByTestId("nav-releases")).toBeVisible();
  });

  it("opens the fold of the page shown, and marks its row when the visitor closes it there", async () => {
    const user = userEvent.setup();
    nav.pathname = "/p/demo/merge-queue/policy";
    setup({ openGroups: [] });
    expect(screen.getByTestId("nav-group-delivery")).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByTestId("nav-mergeQueue")).toHaveAttribute("aria-current", "page");
    expect(screen.getByTestId("nav-group-delivery")).toHaveAttribute("data-active", "false");
    await user.click(screen.getByTestId("nav-group-delivery"));
    expect(screen.getByTestId("nav-mergeQueue")).not.toBeVisible();
    expect(screen.getByTestId("nav-group-delivery")).toHaveAttribute("data-active", "true");
  });

  it("opens a fold's items in a menu beside its icon on the folded sidebar", async () => {
    const user = userEvent.setup();
    nav.pathname = "/p/demo/releases";
    setup({ folded: true });
    const fold = screen.getByTestId("nav-group-delivery");
    expect(fold).toHaveAttribute("data-active", "true");
    expect(screen.queryByTestId("nav-releases")).toBeNull();
    await user.click(fold);
    const menu = await screen.findByRole("menu");
    expect(within(menu).getAllByRole("menuitem").map((item) => item.getAttribute("data-testid"))).toEqual(["nav-mergeQueue", "nav-releases"]);
    expect(within(menu).getByTestId("nav-releases")).toHaveAttribute("aria-current", "page");
  });

  it("puts a plugin's page under the item of its area as a tab, and the pages of no area in Apps, within 15 items", async () => {
    const page = (name: string, extra = {}) => ({ name, title: `Page ${name}`, description: "", icon: "kanban", menu: true, native: false, url: `/v1/plugin-ui/x/demo/1.a/${name}.html`, ...extra });
    const plugin = (name: string, extra = {}) => ({
      name,
      title: name,
      description: "",
      tier: "isolated",
      publisher: "acme",
      version: "1.0.0",
      state: "installed",
      disabled_reason: null,
      enabled: true,
      permissions: [],
      granted: [],
      pending: [],
      config_schema: null,
      pages: [page("board"), page("hidden", { menu: false })],
      enabled_by: null,
      enabled_at: null,
      granted_by: null,
      granted_at: null,
      ...extra,
    });
    api.answers["/v1/projects/demo/plugins"] = [
      plugin("sample"),
      plugin("notes", { tier: "core", pages: [page("entries", { icon: "notebook-pen", native: true, url: null })] }),
      plugin("ledger", {
        pages: [
          page("deliveries", { area: "business" }),
          page("sprint", { area: "development" }),
          page("wiki", { area: "knowledge" }),
          page("tuning", { area: "improvement" }),
          page("odd", { area: "settings" }),
        ],
      }),
      plugin("off", { enabled: false }),
      plugin("broken", { state: "disabled", disabled_reason: "incompatible" }),
    ];
    nav.pathname = "/p/demo/x/ledger/sprint";
    setup();
    const board = await screen.findByTestId("nav-plugin-sample-board");
    expect(board).toHaveAttribute("href", "/p/demo/x/sample/board");
    const links = within(screen.getByRole("navigation", { name: "Điều hướng chính" })).getAllByRole("link", { hidden: true });
    const ids = links.map((link) => link.getAttribute("data-testid"));
    expect(ids.slice(ids.indexOf("nav-agents"))).toEqual([
      "nav-agents",
      "nav-plugin-sample-board",
      "nav-plugin-notes-entries",
      "nav-plugin-ledger-odd",
      "nav-plugins",
    ]);
    expect(ids.length).toBeLessThanOrEqual(15);
    for (const hidden of ["deliveries", "sprint", "wiki", "tuning"]) expect(screen.queryByTestId(`nav-plugin-ledger-${hidden}`)).toBeNull();
    expect(screen.getByTestId("nav-work")).toHaveAttribute("aria-current", "page");
    const tabs = screen.getByTestId("section-tabs");
    expect(tabs).toHaveAttribute("data-section", "work");
    expect(within(tabs).getAllByRole("link").map((link) => link.getAttribute("data-testid"))).toEqual([
      "tab-plugin-ledger-sprint",
      "tab-plans",
      "tab-loop",
      "tab-runs",
      "tab-insights",
      "tab-cronJobs",
    ]);
    expect(within(tabs).getByTestId("tab-plugin-ledger-sprint")).toHaveAttribute("aria-current", "page");
  });

  it("keeps the menu of a project with many plugins within 15 items, the pinned pages alone once one is pinned", async () => {
    const plugin = (name: string, pinned = false) => ({
      name,
      title: name,
      description: "",
      tier: "isolated",
      publisher: "acme",
      version: "1.0.0",
      state: "installed",
      disabled_reason: null,
      enabled: true,
      permissions: [],
      granted: [],
      pending: [],
      config_schema: null,
      pages: [{ name: "board", title: `Board ${name}`, description: "", icon: "kanban", menu: true, native: false, url: `/v1/plugin-ui/${name}/demo/1.a/board.html`, pinned }],
      enabled_by: null,
      enabled_at: null,
      granted_by: null,
      granted_at: null,
    });
    const names = Array.from({ length: 12 }, (_, at) => `app${at}`);
    const linkIds = () =>
      within(screen.getByRole("navigation", { name: "Điều hướng chính" }))
        .getAllByRole("link", { hidden: true })
        .map((link) => link.getAttribute("data-testid"));
    api.answers["/v1/projects/demo/plugins"] = names.map((name) => plugin(name));
    const first = setup();
    await screen.findByTestId("nav-plugin-app0-board");
    expect(linkIds()).toHaveLength(15);
    expect(screen.queryByTestId("nav-plugin-app5-board")).toBeNull();
    first.unmount();

    api.answers["/v1/projects/demo/plugins"] = names.map((name) => plugin(name, name === "app4" || name === "app9"));
    nav.pathname = "/p/demo/x/app7/board";
    setup();
    await screen.findByTestId("nav-plugin-app9-board");
    expect(linkIds().filter((id) => id?.startsWith("nav-plugin-"))).toEqual(["nav-plugin-app4-board", "nav-plugin-app9-board"]);
    expect(linkIds().length).toBeLessThanOrEqual(15);
    expect(screen.getByTestId("nav-plugins")).toHaveAttribute("aria-current", "page");
  });

  it("shows the tabs of the section of the page open, none on a page of its own", async () => {
    nav.pathname = "/p/demo/memories";
    const first = setup();
    const tabs = screen.getByTestId("section-tabs");
    expect(tabs).toHaveAccessibleName("Tri thức");
    expect(within(tabs).getAllByRole("link").map((link) => [link.getAttribute("data-testid"), link.getAttribute("href")])).toEqual([
      ["tab-kg", "/p/demo/kg"],
      ["tab-memories", "/p/demo/memories"],
      ["tab-rules", "/p/demo/rules"],
      ["tab-skills", "/p/demo/skills"],
    ]);
    expect(screen.getByTestId("nav-knowledge")).toHaveAttribute("aria-current", "page");
    first.unmount();
    nav.pathname = "/p/demo";
    setup();
    expect(screen.queryByTestId("section-tabs")).toBeNull();
    expect(screen.getByTestId("nav-overview")).toHaveAttribute("aria-current", "page");
  });

  it("leaves out the pages a hub admin turned off and shows the name and logo of the hub's branding", async () => {
    api.answers["/v1/features"] = {
      features: [
        { id: "chats", layers: ["instance"], enabled: false },
        { id: "curator", layers: ["instance", "project"], enabled: false },
        { id: "kg", layers: ["instance", "project"], enabled: true },
      ],
      projects: [{ project: "demo", values: { kg: false, curator: true } }],
    };
    api.answers["/v1/branding"] = {
      name: "Acme Agents",
      logo_url: "/v1/branding/logo?v=0123456789abcdef",
      favicon_url: null,
      colors: { light: {}, dark: {} },
      version: 2,
    };
    nav.pathname = "/p/demo/agents";
    setup();
    await waitFor(() => expect(screen.getByTestId("nav-knowledge")).toHaveAttribute("href", "/p/demo/memories"));
    expect(within(screen.getByTestId("section-tabs")).getByTestId("tab-curator")).toBeInTheDocument();
    expect(screen.getByTestId("brand")).toHaveTextContent("Acme Agents");
    expect(screen.getByTestId("hub-logo")).toHaveAttribute("src", "/v1/branding/logo?v=0123456789abcdef");
  });

  it("counts open decisions in attention and active runs on Work in running, in words for screen readers", async () => {
    setup();
    await waitFor(() => expect(screen.getByTestId("nav-inbox-count")).toHaveTextContent("2"));
    expect(screen.getByTestId("nav-inbox-count").className).toContain("bg-attention-soft");
    expect(screen.getByTestId("nav-inbox")).toHaveAccessibleName("Inbox, 2 quyết định hoặc đề xuất chờ bạn trả lời");
    await waitFor(() => expect(screen.getByTestId("nav-work-count")).toHaveTextContent("3"));
    expect(screen.getByTestId("nav-work-count").className).toContain("bg-running-soft");
    expect(screen.getByTestId("nav-work")).toHaveAccessibleName("Công việc, 3 run đang hoạt động");
  });

  it("counts the unread messages of the visitor's chats on Home, in attention, and hides the count at zero", async () => {
    api.answers["/v1/chats"] = [
      { id: 1, title: "Release", unread: 2, people: ["octo"], agents: ["reviewer"] },
      { id: 2, title: "Docs", unread: 3, people: ["octo"], agents: [] },
    ];
    const { unmount } = setup();
    await waitFor(() => expect(screen.getByTestId("nav-home-count")).toHaveTextContent("5"));
    expect(screen.getByTestId("nav-home-count").className).toContain("bg-attention-soft");
    expect(screen.getByTestId("nav-home")).toHaveAccessibleName("Trang chủ, 5 tin chat chưa đọc");
    unmount();
    api.answers["/v1/chats"] = [{ id: 1, title: "Release", unread: 0, people: ["octo"], agents: [] }];
    nav.pathname = "/chats/1";
    setup();
    await waitFor(() => expect(screen.getByTestId("nav-inbox-count")).toBeInTheDocument());
    expect(screen.queryByTestId("nav-home-count")).toBeNull();
    expect(screen.getByTestId("nav-home")).toHaveAccessibleName("Trang chủ");
    expect(screen.getByTestId("nav-home")).toHaveAttribute("aria-current", "page");
  });

  it("opens the chats behind Home's count from the count, most unread first, the settle chats as one row", async () => {
    const user = userEvent.setup();
    const chat = (id: number, title: string, unread: number, kind = "group") => ({
      id,
      title,
      kind,
      unread,
      people: ["octo"],
      agents: [],
      direct_agent: null,
      last_message_at: "2026-12-01T00:00:00Z",
    });
    api.answers["/v1/chats"] = [
      chat(1, "Release", 2),
      chat(2, "Ops: demo", 40),
      chat(3, "Conflicts of spec v2", 5, "settle"),
      chat(4, "Conflicts of spec v3", 7, "settle"),
      chat(5, "Quiet", 0),
    ];
    setup();
    const count = await screen.findByTestId("nav-home-menu");
    expect(count).toHaveAccessibleName("Chưa đọc theo chat");
    expect(screen.getByTestId("nav-home-count")).toHaveTextContent("54");
    await user.click(count);
    const menu = await screen.findByRole("menu");
    const rows = within(menu).getAllByTestId("nav-unread-chat");
    expect(rows.map((row) => row.getAttribute("href"))).toEqual(["/chats/2", "/chats/1"]);
    expect(rows[0]).toHaveAccessibleName("Ops: demo, 40 tin chat chưa đọc");
    expect(within(menu).getByTestId("nav-unread-settle")).toHaveAccessibleName("2 chat chốt, 12 tin chat chưa đọc");
    expect(within(menu).getByTestId("nav-unread-settle")).toHaveAttribute("href", "/chats");
    expect(within(menu).queryByTestId("nav-unread-more")).toBeNull();
  });

  it("hides a count at zero, and outside a project shows the menu of the project the switcher stands in with", async () => {
    api.answers["/v1/me/notifications/count"] = { unread: 0, open_decisions: 0, open_proposals: 0, needs_you: 0, needs_you_unread: 0, waits: 0 };
    nav.pathname = "/inbox";
    nav.project = undefined;
    setup();
    await waitFor(() => expect(screen.getByTestId("inbox-bell")).toHaveAttribute("data-unread", "0"));
    expect(screen.queryByTestId("nav-inbox-count")).toBeNull();
    expect(screen.getByTestId("nav-inbox")).toHaveAccessibleName("Inbox");
    expect(screen.getByTestId("nav-inbox")).toHaveAttribute("aria-current", "page");
    expect(await screen.findByTestId("nav-work")).toHaveAttribute("href", "/p/demo/plans");
    expect(screen.getByTestId("nav-work")).not.toHaveAttribute("aria-current");
  });

  it("shows no project's menu outside a project when the visitor can open none", async () => {
    api.answers["/v1/projects"] = [];
    nav.pathname = "/inbox";
    nav.project = undefined;
    setup();
    await waitFor(() => expect(client.getQueryState(queryKeys.projects)?.status).toBe("success"));
    expect(screen.queryByTestId("nav-work")).toBeNull();
  });

  it("shows the fleet line from the machines, with a cobalt dot only while runs go", async () => {
    setup();
    const line = await screen.findByTestId("fleet-line");
    expect(line).toHaveAttribute("href", "/workers");
    expect(line).toHaveAttribute("data-total", "2");
    expect(line).toHaveAttribute("data-runs", "1");
    expect(line).toHaveAttribute("data-tone", "running");
    expect(line).toHaveTextContent("2 máy, 1 run");
  });

  it("says how many machines need you with an amber dot, none online in red, and when they cannot be read", async () => {
    api.answers["/v1/machines"] = machines([
      machine({ key: "a", states: ["disk_low_soon"], needs_you: true }),
      machine({ key: "b", states: ["offline_long"], needs_you: true }),
      machine({ key: "c" }),
    ]);
    const first = setup();
    const line = await screen.findByTestId("fleet-line");
    expect(line).toHaveAttribute("data-tone", "attention");
    expect(line).toHaveTextContent("2 máy cần bạn, 2 trên 3 online");
    expect(line.querySelector(".bg-attention-solid")).not.toBeNull();
    first.unmount();

    api.answers["/v1/machines"] = machines([machine({ key: "a", states: ["offline"] })]);
    const second = setup();
    const offline = await screen.findByTestId("fleet-line");
    expect(offline).toHaveAttribute("data-tone", "danger");
    expect(offline).toHaveTextContent("Không máy nào online, 1 đã đăng ký");
    second.unmount();

    api.answers["/v1/machines"] = machines([machine({ key: "a" })]);
    const third = setup();
    const calm = await screen.findByTestId("fleet-line");
    expect(calm).toHaveAttribute("data-tone", "none");
    expect(calm).toHaveTextContent("1 máy, 0 run");
    expect(calm.querySelector(".rounded-full")).toBeNull();
    third.unmount();

    api.fail.add("/v1/machines");
    setup();
    await waitFor(() => expect(screen.getByTestId("fleet-line")).toHaveTextContent("Không đọc được danh sách máy"));
    expect(screen.getByTestId("fleet-line")).toHaveAttribute("data-tone", "none");
  });

  it("raises the bell's count beside the glyph in attention, not over it", async () => {
    setup();
    const count = await screen.findByTestId("inbox-bell-count");
    expect(count).toHaveTextContent("2");
    expect(count.className).toContain("bg-attention-soft");
    expect(count.className).not.toContain("absolute");
    expect(screen.getByTestId("inbox-bell-glyph").nextElementSibling).toBe(count);
  });
});
