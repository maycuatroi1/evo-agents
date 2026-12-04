// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import type { ChannelTier, NotificationSettings, ProjectNotificationDefaults, TierSetting } from "@/lib/notification-queries";
import { renderVi } from "@/test/render";

import { cellBody, digestProblem, impactOf, kindTable, nextDigestTime, resetBody, toggled } from "./channel-model";
import { NotificationDefaultsPage } from "./defaults-page";
import { NotificationsPage } from "./notifications-page";

type Seen = { method: string; path: string; body: Record<string, unknown> | null };
type Choice = { channel?: string; kind: string; tier: string | null };

const api = vi.hoisted(() => ({
  settings: null as unknown as NotificationSettings,
  defaults: null as unknown as ProjectNotificationDefaults,
  role: "admin" as string | null,
  seen: [] as Seen[],
}));

/** The hub's answer to a PUT of tiers: the rows named take the tier, or go back to the suggested one on null. */
function applied<R extends { kind: string; tier: string; chosen: boolean }>(rows: R[], choices: Choice[] | undefined, channel: (row: R) => string | undefined, suggested: (row: R) => string): R[] {
  return rows.map((row) => {
    const choice = choices?.find((one) => one.channel === channel(row) && one.kind === row.kind);
    return choice ? { ...row, tier: choice.tier ?? suggested(row), chosen: choice.tier !== null } : row;
  });
}

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async (request) => {
        const path = new URL(request.url).pathname;
        const text = await request.clone().text();
        const body = text ? JSON.parse(text) : null;
        if (path === "/v1/auth/web/csrf") return Response.json({ csrf: "csrf-1", header: "X-Evo-CSRF" });
        api.seen.push({ method: request.method, path, body });
        if (path === "/v1/me/notification-settings" && request.method === "GET") return Response.json(api.settings);
        if (path === "/v1/me/notification-settings" && request.method === "PUT") {
          api.settings = {
            ...api.settings,
            channel_tiers: applied(api.settings.channel_tiers ?? [], body?.channel_tiers, (row) => row.channel, (row) => row.suggested),
            tiers: applied(api.settings.tiers, body?.tiers, () => undefined, (row) => (row.kind === "decision" ? "interrupt" : "brief")),
            ...(body?.digest_times ? { digest_times: body.digest_times as string[], digest_times_chosen: true } : {}),
            ...(body?.watch ? { watch: body.watch as "mine" | "all" } : {}),
          };
          return Response.json(api.settings);
        }
        if (path === "/v1/push/config") return Response.json({ vapid_public_key: null, senders: { webpush: false, apns: false, fcm: false } });
        if (path === "/v1/me/push/devices") return Response.json({ devices: [] });
        if (path === "/v1/projects/atlas/notification-defaults" && request.method === "GET") return Response.json(api.defaults);
        if (path === "/v1/projects/atlas/notification-defaults" && request.method === "PUT") {
          api.defaults = { ...api.defaults, channel_tiers: applied(api.defaults.channel_tiers, body?.channel_tiers, (row) => row.channel, (row) => row.suggested) };
          return Response.json(api.defaults);
        }
        if (path === "/v1/projects/atlas") return Response.json({ name: "atlas", role: api.role });
        return Response.json({ error: "not_found", message: "no route" }, { status: 404 });
      },
    }),
}));
vi.mock("next/navigation", () => ({ usePathname: () => "/settings/notifications" }));

const row = (kind: string, suggested: ChannelTier["suggested"], extra: Partial<ChannelTier> = {}, channel = "telegram"): ChannelTier => ({ channel, kind, tier: suggested, chosen: false, suggested, ...extra });
// The member linked telegram and matrix (a core plugin's channel); a channel they did not link is not in the list.
const ROWS: ChannelTier[] = [
  row("decision", "now"),
  row("run_failed", "now"),
  row("plan_finished", "digest"),
  row("release", "digest", { tier: "now", chosen: true }),
  row("autonomy", "off"),
  row("decision", "now", {}, "matrix"),
];
const push = (kind: string, tier: TierSetting["tier"], chosen = false): TierSetting => ({ kind, tier, chosen });
// today goes to push alone: no chat channel has a row for it.
const PUSH: TierSetting[] = [push("decision", "interrupt"), push("plan_finished", "brief"), push("today", "brief"), push("run_failed", "off", true)];

function settings(extra: Partial<NotificationSettings> = {}): NotificationSettings {
  return {
    notices: [{ kind: "run_outputs", on: true }],
    hide_details: false,
    tiers: PUSH,
    quiet_hours: null,
    time_zone: "Asia/Ho_Chi_Minh",
    time_zone_chosen: true,
    digest_at: "07:30",
    channel_tiers: ROWS,
    channel_projects: [
      { project: "atlas", on: true },
      { project: "borealis", on: false },
    ],
    watch: "mine",
    recent_counts: [
      { kind: "plan_finished", count: 7 },
      { kind: "decision", count: 2 },
    ],
    digest_times: ["08:30", "12:00", "17:30"],
    digest_times_chosen: false,
    digest_skip_weekend: true,
    coalesce: true,
    quiet_channels: ["push", "telegram", "matrix"],
    quiet_channels_chosen: false,
    ...extra,
  };
}

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  renderVi(
    <QueryClientProvider client={client}>
      <NotificationsPage initialError={null} />
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

const writes = () => api.seen.filter((request) => request.method === "PUT");

/** The tier cell of a kind on a channel, in the table on the page. */
function cellOf(table: HTMLElement, kind: string, channel: string): HTMLElement {
  const line = within(table)
    .getAllByTestId("kind-row")
    .find((one) => one.getAttribute("data-kind") === kind);
  if (!line) throw new Error(`no row of ${kind}`);
  const cell = line.querySelector<HTMLElement>(`td[data-channel="${channel}"] [data-testid="tier-cell"]`);
  if (!cell) throw new Error(`no cell of ${kind} on ${channel}`);
  return cell;
}

beforeEach(() => {
  api.settings = settings();
  api.seen = [];
  api.role = "admin";
  api.defaults = { project: "atlas", channel_tiers: [row("decision", "now"), row("plan_finished", "digest", { tier: "off", chosen: true })], updated_by: "maya", updated_at: "2026-12-01T03:00:00Z" };
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

describe("the pure parts", () => {
  it("puts each kind in a row grouped by the suggested tier, a column per linked chat channel and one for push", () => {
    const table = kindTable(ROWS, PUSH, settings().recent_counts ?? []);
    expect(table.columns).toEqual(["telegram", "matrix", "push"]);
    expect(table.groups.map((group) => [group.tier, group.rows.map((one) => one.kind)])).toEqual([
      ["now", ["decision", "run_failed"]],
      ["digest", ["release", "today", "plan_finished"]],
      ["off", ["autonomy"]],
    ]);
    const decision = table.groups[0].rows[0];
    expect(decision.cells.push).toEqual({ tier: "now", chosen: false, suggested: "now" });
    expect(table.groups[1].rows[1].cells.telegram).toBeUndefined(); // today never reaches a chat channel
    expect(table.groups[0].rows[1].cells.push).toEqual({ tier: "off", chosen: true, suggested: "now" });
  });

  it("counts what the last 10 days would have done on each channel under the tiers shown", () => {
    expect(impactOf(kindTable(ROWS, PUSH, settings().recent_counts ?? []))).toEqual({
      telegram: { now: 2, digest: 7, off: 0 },
      matrix: { now: 2, digest: 0, off: 0 },
      push: { now: 2, digest: 7, off: 0 },
    });
  });

  it("builds the bodies: a chat channel's tier, push's in its own words, and a reset of every chosen cell", () => {
    expect(cellBody("telegram", "release", "off")).toEqual({ channel_tiers: [{ channel: "telegram", kind: "release", tier: "off" }] });
    expect(cellBody("push", "plan_finished", "now")).toEqual({ tiers: [{ kind: "plan_finished", tier: "interrupt" }] });
    expect(cellBody("push", "plan_finished", "digest")).toEqual({ tiers: [{ kind: "plan_finished", tier: "brief" }] });
    expect(resetBody(kindTable(ROWS, PUSH))).toEqual({
      channel_tiers: [{ channel: "telegram", kind: "release", tier: null }],
      tiers: [{ kind: "run_failed", tier: null }],
    });
    expect(resetBody(kindTable([row("decision", "now")], [push("decision", "interrupt")]))).toBeNull();
  });

  it("checks the digest times as the hub does, and offers the hour after the last", () => {
    expect(digestProblem([])).toBe("none");
    expect(digestProblem(["8:30"])).toBe("time");
    expect(digestProblem(["08:30", "08:30"])).toBe("twice");
    expect(digestProblem(["08:30", "12:00"])).toBeNull();
    expect(nextDigestTime(["08:30", "12:00"])).toBe("13:00");
    expect(nextDigestTime(["23:00"])).toBe("16:00");
    expect(toggled(["push"], "telegram", true)).toEqual(["push", "telegram"]);
    expect(toggled(["push", "telegram"], "push", false)).toEqual(["telegram"]);
  });
});

describe("the channels of the member", () => {
  it("shows a card per channel with what the last 10 days would have done, and a column per channel in the table", async () => {
    setup();
    const cards = await screen.findAllByTestId("channel-card");
    expect(cards.map((card) => card.getAttribute("data-channel"))).toEqual(["telegram", "matrix", "push"]);
    expect(within(cards[0]).getAllByTestId("impact").map((one) => one.textContent)).toEqual(["2 gửi ngay", "7 vào tóm tắt", "0 chỉ ở Inbox"]);
    const table = screen.getByTestId("kind-table");
    expect(within(table).getAllByTestId("tier-column").map((one) => one.getAttribute("data-channel"))).toEqual(["telegram", "matrix", "push"]);
    expect(within(table).getAllByTestId("kind-group").map((group) => group.getAttribute("data-tier"))).toEqual(["now", "digest"]);
    expect(cellOf(table, "release", "telegram")).toHaveAttribute("data-chosen", "true");
    expect(within(cellOf(table, "plan_finished", "telegram")).getByTestId("tier-cell-digest")).toHaveAttribute("aria-pressed", "true");
    const planFinished = within(table)
      .getAllByTestId("kind-row")
      .find((one) => one.getAttribute("data-kind") === "plan_finished")!;
    expect(within(planFinished).getByTestId("kind-count")).toHaveTextContent("7");
    expect(within(planFinished).getByTestId("tier-cell-none")).toBeInTheDocument(); // matrix has no row for it
    expect(screen.queryByTestId("tiers-card")).toBeNull(); // push's tiers are the table's last column
  });

  it("folds the kinds nobody got lately or chose, and shows them on request", async () => {
    const user = setup();
    const table = await screen.findByTestId("kind-table");
    expect(within(table).queryAllByTestId("kind-row").map((one) => one.getAttribute("data-kind"))).not.toContain("autonomy");
    await user.click(screen.getByTestId("kinds-more"));
    expect(within(table).getAllByTestId("kind-group").map((group) => group.getAttribute("data-tier"))).toEqual(["now", "digest", "off"]);
    expect(within(table).getAllByTestId("kind-row").map((one) => one.getAttribute("data-kind"))).toContain("autonomy");
  });

  it("sets a kind on a chat channel and on push, updates what the last 10 days would have done, and goes back to suggested", async () => {
    const user = setup();
    const table = await screen.findByTestId("kind-table");
    await user.click(within(cellOf(table, "plan_finished", "telegram")).getByTestId("tier-cell-now"));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ channel_tiers: [{ channel: "telegram", kind: "plan_finished", tier: "now" }] });
    await waitFor(() => expect(cellOf(table, "plan_finished", "telegram")).toHaveAttribute("data-chosen", "true"));
    const telegram = screen.getAllByTestId("channel-card")[0];
    expect(within(telegram).getAllByTestId("impact")[0]).toHaveTextContent("9 gửi ngay");
    await user.click(within(cellOf(table, "plan_finished", "push")).getByTestId("tier-cell-off"));
    await waitFor(() => expect(writes()).toHaveLength(2));
    expect(writes()[1].body).toEqual({ tiers: [{ kind: "plan_finished", tier: "off" }] });
    await waitFor(() => expect(cellOf(table, "plan_finished", "push")).toHaveAttribute("data-tier", "off"));
    await user.click(screen.getByTestId("channel-reset"));
    await waitFor(() => expect(writes()).toHaveLength(3));
    expect(writes()[2].body).toEqual({
      channel_tiers: [
        { channel: "telegram", kind: "release", tier: null },
        { channel: "telegram", kind: "plan_finished", tier: null },
      ],
      tiers: [
        { kind: "run_failed", tier: null },
        { kind: "plan_finished", tier: null },
      ],
    });
  });

  it("shows push's own card and no channel card for a member without a chat channel", async () => {
    api.settings = settings({ channel_tiers: [] });
    setup();
    await screen.findByTestId("notification-settings");
    expect(screen.getByTestId("tiers-card")).toBeInTheDocument();
    expect(screen.queryByTestId("channels-card")).toBeNull();
    expect(screen.queryByTestId("channel-cards")).toBeNull();
    expect(screen.queryByTestId("digest-card")).toBeNull();
    expect(screen.queryByTestId("projects-card")).toBeNull();
  });
});

describe("digest times, scope and watching", () => {
  it("adds a digest time and saves the list sorted, refusing a time twice before it goes out", async () => {
    const user = setup();
    const form = await screen.findByTestId("digest-times-form");
    await user.click(within(form).getByTestId("digest-time-add"));
    const inputs = within(form).getAllByTestId("digest-time-input");
    expect(inputs).toHaveLength(4);
    expect(inputs[3]).toHaveValue("18:30");
    await user.click(within(form).getByTestId("digest-time-add"));
    const added = within(form).getAllByTestId("digest-time-input")[4];
    await user.clear(added);
    await user.type(added, "08:30");
    await user.click(within(form).getByTestId("digest-save"));
    expect(await within(form).findByTestId("digest-problem")).toHaveTextContent("Mỗi giờ chỉ xuất hiện một lần");
    expect(writes()).toHaveLength(0);
    await user.clear(added);
    await user.type(added, "07:00");
    await user.click(within(form).getByTestId("digest-save"));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ digest_times: ["07:00", "08:30", "12:00", "17:30", "18:30"] });
  });

  it("turns a project off on the channels, turns coalescing off, and links to the project's defaults", async () => {
    const user = setup();
    const scope = await screen.findByTestId("projects-card");
    await user.click(within(scope).getByTestId("channel-project-atlas-switch"));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ channel_projects: [{ project: "atlas", on: false }] });
    await user.click(within(scope).getByTestId("digest-coalesce-switch"));
    await waitFor(() => expect(writes()).toHaveLength(2));
    expect(writes()[1].body).toEqual({ coalesce: false });
    const links = within(scope).getAllByTestId("channel-project-defaults");
    expect(links[0]).toHaveAttribute("href", "/p/atlas/notifications");
  });

  it("chooses whether the work the member only watches reaches the channels, and holds a channel in the quiet hours", async () => {
    const user = setup();
    await user.selectOptions(await screen.findByTestId("watch-select"), "all");
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ watch: "all" });
    await user.click(screen.getByTestId("quiet-matrix-switch"));
    await waitFor(() => expect(writes()).toHaveLength(2));
    expect(writes()[1].body).toEqual({ quiet_channels: ["push", "telegram"] });
  });
});

describe("the defaults of a project", () => {
  function open() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    renderVi(
      <QueryClientProvider client={client}>
        <NotificationDefaultsPage project="atlas" initialError={null} />
      </QueryClientProvider>,
    );
    return userEvent.setup();
  }

  it("lets an admin of the project set a kind on a channel for the members who chose none, and go back to suggested", async () => {
    const user = open();
    const table = await screen.findByTestId("defaults-table");
    expect(within(table).getAllByTestId("tier-column").map((one) => one.getAttribute("data-channel"))).toEqual(["telegram"]);
    await waitFor(() => expect(within(cellOf(table, "decision", "telegram")).getByTestId("tier-cell-digest")).not.toBeDisabled());
    await user.click(within(cellOf(table, "decision", "telegram")).getByTestId("tier-cell-digest"));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({ path: "/v1/projects/atlas/notification-defaults", body: { channel_tiers: [{ channel: "telegram", kind: "decision", tier: "digest" }] } });
    await waitFor(() => expect(cellOf(table, "decision", "telegram")).toHaveAttribute("data-chosen", "true"));
    await user.click(screen.getByTestId("defaults-reset"));
    await waitFor(() => expect(writes()).toHaveLength(2));
    expect(writes()[1].body).toEqual({
      channel_tiers: [
        { channel: "telegram", kind: "decision", tier: null },
        { channel: "telegram", kind: "plan_finished", tier: null },
      ],
    });
  });

  it("shows a writer the defaults and no way to change them", async () => {
    api.role = "writer";
    open();
    const table = await screen.findByTestId("defaults-table");
    await screen.findByTestId("defaults-readonly");
    for (const one of within(table).getAllByTestId("tier-cell")) {
      for (const button of within(one).getAllByRole("button")) expect(button).toBeDisabled();
    }
    expect(screen.queryByTestId("defaults-reset")).toBeNull();
  });
});
