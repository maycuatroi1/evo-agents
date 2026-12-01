// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import { machineDetail, machineWorker } from "@/test/fixtures/machines";
import { renderVi } from "@/test/render";

import type { MachineDetail } from "./queries";

const search = vi.hoisted(() => ({ value: "" }));
const hub = vi.hoisted(() => ({
  me: { login: "octo", admin: false },
  detail: null as unknown,
  posts: [] as string[],
  asked: [] as string[],
}));

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async (request) => {
        const url = new URL(request.url);
        if (url.pathname === "/v1/auth/whoami") return Response.json({ ...hub.me, token: {}, grants: [] });
        if (url.pathname === "/v1/auth/web/csrf") return Response.json({ csrf: "csrf-1", header: "X-Evo-CSRF" });
        if (request.method === "POST") {
          hub.posts.push(url.pathname);
          return Response.json(machineWorker());
        }
        if (url.pathname.startsWith("/v1/machines/")) {
          hub.asked.push(`${url.pathname}${url.search}`);
          return hub.detail ? Response.json(hub.detail) : Response.json({ detail: "not here" }, { status: 404 });
        }
        return Response.json({ detail: "not here" }, { status: 404 });
      },
    }),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/workers/machines/m-0123456789abcdef",
  useSearchParams: () => new URLSearchParams(search.value),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

const { MachinePage, MachineView } = await import("./machine-page");

beforeEach(() => {
  search.value = "";
  hub.me = { login: "octo", admin: false };
  hub.detail = null;
  hub.posts = [];
  hub.asked = [];
});

function client() {
  return new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
}

function show(detail: MachineDetail) {
  renderVi(
    <QueryClientProvider client={client()}>
      <MachineView machine={detail} />
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

const LOW = machineDetail({
  hostname: "lumen-build",
  states: ["disk_low_soon", "busy"],
  needs_you: true,
  slots: { held: 2, total: 8 },
  worker_counts: { online: 3, draining: 0, offline: 0, total: 3 },
  disk: { free_gb: 28, total_gb: 482, reserve_gb: 20, headroom_gb: 5, engine_gb: 81.4, engine_unused_gb: 47.1, band: "ok" },
  workers: [
    machineWorker({ id: 1, name: "lumen-a", owner: "octo", agent_commit: "a".repeat(40), nightly: { commit: "b".repeat(40), read_at: "2026-12-01T09:00:00Z" }, features: ["update_now"] } as never),
    machineWorker({ id: 2, name: "lumen-b", owner: "octo" }),
    machineWorker({ id: 3, name: "lumen-c", owner: "hubot", held_runs: 2 }),
  ],
  logins: [
    { runtime: "claude-code", state: "ok", workers: 2 },
    { runtime: "claude-code", state: "unauthorized", workers: 1 },
  ],
});

describe("machine page", () => {
  it("names the machine with its pills and facts, and writes each figure and peak of the Health card as text", () => {
    show(LOW);
    const page = screen.getByTestId("machine-page");
    expect(within(page).getByRole("heading", { level: 1 })).toHaveTextContent("lumen-build");
    expect(within(page).getAllByTestId("machine-state").map((pill) => pill.dataset.status)).toEqual(["disk_low_soon", "busy"]);
    expect(page).toHaveTextContent("Máy, linux x86_64. 3 worker của octo");
    expect(screen.getByTestId("health-cpu-figure")).toHaveTextContent("19%");
    expect(screen.getByTestId("health-cpu-peak")).toHaveTextContent("Cao nhất 25%");
    expect(screen.getByTestId("health-memory-figure")).toHaveTextContent("67%");
    expect(screen.getByTestId("health-disk-figure")).toHaveTextContent("28,0 GB");
    const disk = screen.getByTestId("health-disk");
    expect(disk).toHaveTextContent("30 GB, sắp đầy");
    expect(disk).toHaveTextContent("20 GB, ngừng run");
    expect(screen.getByTestId("health-cpu-chart")).toHaveAttribute("role", "img");
    expect(screen.getByTestId("health-cpu-chart").getAttribute("aria-label")).toMatch(/^CPU: trong 24 giờ gần nhất, từ 19% đến 19%\.$/);
  });

  it("shows the amber disk note with the cleanup command, what Docker keeps, and no button that runs it", () => {
    show(LOW);
    const note = screen.getByTestId("machine-disk-note");
    expect(note).toHaveAttribute("role", "note");
    expect(note).toHaveTextContent("Ổ đĩa sắp đầy.");
    expect(note).toHaveTextContent("Trống 28,0 GB trên 482 GB.");
    expect(note).toHaveTextContent("Dưới 20 GB thì hub không giao run cho 3 worker của máy; trên 25 GB chúng nhận run trở lại.");
    expect(note).toHaveTextContent("Docker giữ 47,1 GB không dùng tới.");
    expect(within(note).getByTestId("machine-cleanup-command")).toHaveTextContent("docker image prune --all --filter until=72h");
    expect(within(note).getByTestId("need-cleanup")).toHaveTextContent("Chép lệnh dọn dẹp");
  });

  it("says nothing of the disk while it is fine, and offers no cleanup when Docker keeps nothing unused", () => {
    show(machineDetail());
    expect(screen.queryByTestId("machine-disk-note")).toBeNull();
    expect(screen.getByTestId("machine-healthy")).toHaveClass("sr-only");
    show(machineDetail({ states: ["no_runs_disk"], disk: { free_gb: 12, total_gb: 231, reserve_gb: 20, engine_unused_gb: 0, band: "low" } }));
    const note = screen.getByTestId("machine-disk-note");
    expect(note).toHaveTextContent("Ngừng run vì ổ đĩa.");
    expect(within(note).queryByTestId("machine-cleanup-command")).toBeNull();
  });

  it("draws the 24 hour heartbeat strip from the 96 bars the hub recorded, with the counts and the latest gap in words", () => {
    const base = machineDetail();
    const bars = base.heartbeat.bars.map((bar, index) => (index === 90 ? { ...bar, received: 12, missed: 3 } : index < 4 ? { ...bar, received: 0 } : bar));
    show({
      ...base,
      heartbeat: { ...base.heartbeat, bars, received: 1377, missed: 3, gaps: [{ start: bars[90].at, minutes: 3 }], gap_count: 1 },
    });
    const strip = screen.getByTestId("heartbeat-strip");
    const cells = strip.querySelectorAll("[data-state]");
    expect(cells).toHaveLength(96);
    expect(cells[0]).toHaveAttribute("data-state", "unknown");
    expect(cells[90]).toHaveAttribute("data-state", "missed");
    expect(screen.getByTestId("heartbeat-summary")).toHaveTextContent(
      "Trong 24 giờ gần nhất: 1377 phút có heartbeat, 3 phút không có, 60 phút chưa ghi nhận. 1 khoảng trống. Khoảng trống gần nhất: 3 phút",
    );
  });

  it("lists runtimes with their logins, daemons and the workers on the machine", () => {
    show(LOW);
    const logins = screen.getByTestId("machine-logins");
    expect(logins).toHaveTextContent("Claude Code");
    expect(logins).toHaveTextContent("2 trên 3 đã đăng nhập");
    expect(logins).toHaveTextContent("1 chưa đăng nhập");
    expect(screen.getByTestId("machine-daemons")).toHaveTextContent("0.77.6");
    const rows = within(screen.getByTestId("machine-page-workers")).getAllByRole("row").filter((row) => row.dataset.workerName);
    expect(rows.map((row) => row.dataset.workerName)).toEqual(["lumen-c", "lumen-a", "lumen-b"]);
  });

  it("drains only the visitor's workers, once the machine's name is typed", async () => {
    const user = show(LOW);
    const drain = await screen.findByTestId("machine-drain-all");
    expect(drain).toHaveAttribute("data-count", "2");
    await user.click(drain);
    const dialog = await screen.findByTestId("drain-machine-dialog");
    await user.click(within(dialog).getByTestId("drain-machine-dialog-confirm"));
    expect(hub.posts).toEqual([]);
    await user.click(within(dialog).getByTestId("drain-machine-dialog-name"));
    await user.paste("lumen-build");
    await user.click(within(dialog).getByTestId("drain-machine-dialog-confirm"));
    await waitFor(() => expect(hub.posts).toEqual(["/v1/workers/1/drain", "/v1/workers/2/drain"]));
  });

  it("asks Update now of the visitor's workers that run another commit than nightly", async () => {
    const user = show(LOW);
    const update = await screen.findByTestId("machine-update-all");
    expect(update).toHaveAttribute("data-count", "1");
    await user.click(update);
    await waitFor(() => expect(hub.posts).toEqual(["/v1/workers/1/update-now"]));
  });

  it("is not found for a machine none of the visitor's workers runs on, and reads the range from the URL", async () => {
    renderVi(
      <QueryClientProvider client={client()}>
        <MachinePage machineKey="m-ffffffffffffffff" initialError={null} />
      </QueryClientProvider>,
    );
    expect(await screen.findByText("Không tìm thấy máy")).toBeInTheDocument();
    hub.detail = machineDetail({ range: "7d", bucket_minutes: 30 });
    search.value = "range=7d";
    renderVi(
      <QueryClientProvider client={client()}>
        <MachinePage machineKey="m-0123456789abcdef" initialError={null} />
      </QueryClientProvider>,
    );
    expect(await screen.findByTestId("machine-page")).toBeInTheDocument();
    expect(hub.asked).toContain("/v1/machines/m-0123456789abcdef?range=7d");
    expect(screen.getByTestId("machine-range-7d")).toHaveAttribute("aria-pressed", "true");
  });
});
