// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import type { ChannelTier, NotificationSettings, ProjectNotificationDefaults } from "@/lib/notification-queries";
import { renderVi } from "@/test/render";

import { channelTierBody, digestProblem, nextDigestTime, resetBody, tierGroupsOf, toggled } from "./channel-model";
import { NotificationDefaultsPage } from "./defaults-page";
import { NotificationsPage } from "./notifications-page";

type Seen = { method: string; path: string; body: Record<string, unknown> | null };

const api = vi.hoisted(() => ({
  settings: null as unknown as NotificationSettings,
  defaults: null as unknown as ProjectNotificationDefaults,
  role: "admin" as string | null,
  seen: [] as Seen[],
}));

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
            channel_tiers: (api.settings.channel_tiers ?? []).map((row) => {
              const choice = (body?.channel_tiers as { channel: string; kind: string; tier: ChannelTier["tier"] | null }[] | undefined)?.find((one) => one.channel === row.channel && one.kind === row.kind);
              return choice ? { ...row, tier: choice.tier ?? row.suggested, chosen: choice.tier !== null } : row;
            }),
            ...(body?.digest_times ? { digest_times: body.digest_times as string[], digest_times_chosen: true } : {}),
            ...(body?.watch ? { watch: body.watch as "mine" | "all" } : {}),
          };
          return Response.json(api.settings);
        }
        if (path === "/v1/push/config") return Response.json({ vapid_public_key: null, senders: { webpush: false, apns: false, fcm: false } });
        if (path === "/v1/me/push/devices") return Response.json({ devices: [] });
        if (path === "/v1/projects/atlas/notification-defaults" && request.method === "GET") return Response.json(api.defaults);
        if (path === "/v1/projects/atlas/notification-defaults" && request.method === "PUT") {
          const choice = (body?.channel_tiers as { channel: string; kind: string; tier: ChannelTier["tier"] | null }[])[0];
          api.defaults = {
            ...api.defaults,
            channel_tiers: api.defaults.channel_tiers.map((row) => (row.channel === choice.channel && row.kind === choice.kind ? { ...row, tier: choice.tier ?? row.suggested, chosen: choice.tier !== null } : row)),
          };
          return Response.json(api.defaults);
        }
        if (path === "/v1/projects/atlas") return Response.json({ name: "atlas", role: api.role });
        return Response.json({ error: "not_found", message: "no route" }, { status: 404 });
      },
    }),
}));
vi.mock("next/navigation", () => ({ usePathname: () => "/settings/notifications" }));

const row = (kind: string, suggested: ChannelTier["suggested"], extra: Partial<ChannelTier> = {}, channel = "telegram"): ChannelTier => ({ channel, kind, tier: suggested, chosen: false, suggested, ...extra });
const ROWS: ChannelTier[] = [row("decision", "now"), row("run_failed", "now"), row("plan_finished", "digest"), row("release", "digest", { tier: "now", chosen: true }), row("today", "off"), row("decision", "now", {}, "matrix")];

function settings(extra: Partial<NotificationSettings> = {}): NotificationSettings {
  return {
    notices: [{ kind: "run_outputs", on: true }],
    hide_details: false,
    tiers: [],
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
  it("groups a channel's kinds by the tier the hub suggests, the first kinds first, then the busiest", () => {
    const groups = tierGroupsOf(ROWS, "telegram", settings().recent_counts ?? []);
    expect(groups.map((group) => [group.tier, group.rows.map((one) => one.kind)])).toEqual([
      ["now", ["decision", "run_failed"]],
      ["digest", ["release", "plan_finished"]],
      ["off", ["today"]],
    ]);
  });

  it("builds the bodies: a tier, the suggested one as null, and a reset of each chosen kind", () => {
    expect(channelTierBody("telegram", "release", "off")).toEqual({ channel_tiers: [{ channel: "telegram", kind: "release", tier: "off" }] });
    expect(channelTierBody("telegram", "release", "default")).toEqual({ channel_tiers: [{ channel: "telegram", kind: "release", tier: null }] });
    expect(resetBody("telegram", [ROWS[3]])).toEqual({ channel_tiers: [{ channel: "telegram", kind: "release", tier: null }] });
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

describe("the chat channels of the member", () => {
  it("shows each channel with its kinds grouped by the suggested tier and the notices of the last 10 days", async () => {
    setup();
    const sections = await screen.findAllByTestId("channel-section");
    expect(sections.map((section) => section.getAttribute("data-channel"))).toEqual(["telegram", "matrix"]);
    const telegram = within(sections[0]);
    expect(telegram.getAllByTestId("channel-group").map((group) => group.getAttribute("data-tier"))).toEqual(["now", "digest", "off"]);
    const planFinished = telegram.getAllByTestId("channel-tier").find((one) => one.getAttribute("data-kind") === "plan_finished")!;
    expect(within(planFinished).getByTestId("channel-tier-count")).toHaveTextContent("7 tin trong 10 ngày");
    expect(within(planFinished).getByTestId("channel-tier-select")).toHaveValue("default");
    const release = telegram.getAllByTestId("channel-tier").find((one) => one.getAttribute("data-kind") === "release")!;
    expect(within(release).getByTestId("channel-tier-select")).toHaveValue("now");
  });

  it("sets one kind on one channel and puts a kind back to the suggested tier", async () => {
    const user = setup();
    const sections = await screen.findAllByTestId("channel-section");
    const planFinished = within(sections[0]).getAllByTestId("channel-tier").find((one) => one.getAttribute("data-kind") === "plan_finished")!;
    await user.selectOptions(within(planFinished).getByTestId("channel-tier-select"), "now");
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ channel_tiers: [{ channel: "telegram", kind: "plan_finished", tier: "now" }] });
    await user.click(within(sections[0]).getByTestId("channel-reset"));
    await waitFor(() => expect(writes()).toHaveLength(2));
    expect(writes()[1].body).toEqual({
      channel_tiers: [
        { channel: "telegram", kind: "plan_finished", tier: null },
        { channel: "telegram", kind: "release", tier: null },
      ],
    });
  });

  it("shows no channel card and no digest card for a member without a chat channel", async () => {
    api.settings = settings({ channel_tiers: [] });
    setup();
    await screen.findByTestId("notification-settings");
    expect(screen.queryByTestId("channels-card")).toBeNull();
    expect(screen.queryByTestId("digest-card")).toBeNull();
    expect(screen.queryByTestId("projects-card")).toBeNull();
  });
});

describe("digest times, projects and watching", () => {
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

  it("turns a project off on the channels and links to the project's defaults", async () => {
    const user = setup();
    const atlas = await screen.findByTestId("channel-project-atlas-switch");
    await user.click(atlas);
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ channel_projects: [{ project: "atlas", on: false }] });
    const links = screen.getAllByTestId("channel-project-defaults");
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

  it("lets an admin of the project set a kind on a channel for the members who chose none", async () => {
    const user = open();
    const rows = await screen.findAllByTestId("channel-tier");
    await waitFor(() => expect(within(rows[0]).getByTestId("channel-tier-select")).not.toBeDisabled());
    await user.selectOptions(within(rows[0]).getByTestId("channel-tier-select"), "digest");
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({ path: "/v1/projects/atlas/notification-defaults", body: { channel_tiers: [{ channel: "telegram", kind: "decision", tier: "digest" }] } });
  });

  it("shows a writer the defaults and no way to change them", async () => {
    api.role = "writer";
    open();
    const rows = await screen.findAllByTestId("channel-tier");
    await screen.findByTestId("defaults-readonly");
    for (const one of rows) expect(within(one).getByTestId("channel-tier-select")).toBeDisabled();
  });
});
