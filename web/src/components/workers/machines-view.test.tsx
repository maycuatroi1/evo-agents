// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { machine, machines, machineWorker } from "@/test/fixtures/machines";
import { renderVi } from "@/test/render";

import type { Machines, Worker } from "./queries";

const search = vi.hoisted(() => ({ value: "" }));

vi.mock("next/navigation", () => ({
  usePathname: () => "/workers",
  useSearchParams: () => new URLSearchParams(search.value),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

const { MachinesView } = await import("./machines-view");

function show(data: Machines, workers: Worker[] = []) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  renderVi(
    <QueryClientProvider client={client}>
      <MachinesView data={data} workers={workers} />
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

const FULL = machine({
  key: "m-full",
  hostname: "lumen-02",
  states: ["no_runs_disk"],
  needs_you: true,
  disk: { free_gb: 8.2, total_gb: 231, reserve_gb: 20, band: "below_reserve" },
});
const GONE = machine({
  key: "m-gone",
  hostname: "lumen-03",
  states: ["offline_long"],
  needs_you: true,
  worker_counts: { online: 0, draining: 0, offline: 1, total: 1 },
  last_heartbeat_at: "2026-11-01T10:00:00Z",
});
const QUIET = machine({ key: "m-quiet", hostname: "lumen-01" });

describe("machines view: the page", () => {
  it("says nothing of a healthy, idle machine but the sr-only words, and pills the unusual ones", () => {
    show(machines([FULL, GONE, QUIET]));
    const rows = within(screen.getByTestId("machines-table")).getAllByRole("row").filter((row) => row.dataset.machineKey);
    const quiet = rows.find((row) => row.dataset.machineKey === "m-quiet")!;
    expect(within(quiet).queryByTestId("machine-state")).toBeNull();
    expect(within(quiet).getByTestId("machine-healthy")).toHaveClass("sr-only");
    expect(within(quiet).getByTestId("machine-healthy")).toHaveTextContent("Ổn, đang rảnh");
    const full = rows.find((row) => row.dataset.machineKey === "m-full")!;
    expect(within(full).getByTestId("machine-state")).toHaveTextContent("Ngừng run: ổ đĩa");
    expect(within(full).getByTestId("meter-tick")).toBeInTheDocument();
  });

  it("puts Needs you on top with the one thing to do for each machine", () => {
    show(machines([FULL, GONE, QUIET]), [machineWorker({ id: 3, name: "lumen-03", hostname: "lumen-03", machine: "m-gone", status: "offline" })]);
    const needs = screen.getByTestId("needs-you");
    expect(within(needs).getByTestId("needs-you-count")).toHaveTextContent("2");
    expect(within(needs).getByTestId("need-cleanup")).toHaveTextContent("Chép lệnh dọn dẹp");
    expect(within(needs).getByTestId("need-revoke")).toHaveTextContent("Thu hồi");
  });

  it("shows no Needs you card while every machine is fine, and four figures in the strip", () => {
    show(machines([QUIET]));
    expect(screen.queryByTestId("needs-you")).toBeNull();
    const strip = screen.getByTestId("machines-summary");
    for (const id of ["online", "slots", "disk", "memory"]) expect(within(strip).getByTestId(`summary-${id}`)).toBeInTheDocument();
    expect(within(strip).getByTestId("summary-online-value")).toHaveTextContent("1 / 1");
  });

  it("opens a row onto the workers on that machine", async () => {
    const user = show(machines([QUIET]), [machineWorker({ id: 1, name: "lumen-01-a", machine: "m-quiet" })]);
    expect(screen.queryByTestId("machine-workers")).toBeNull();
    const toggle = screen.getByTestId("machine-expand");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const inner = screen.getByTestId("machine-workers");
    expect(within(inner).getByText("lumen-01-a")).toBeInTheDocument();
    expect(within(inner).getByTestId("worker-status")).toHaveAttribute("data-status", "idle");
  });
});
