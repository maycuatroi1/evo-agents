// @vitest-environment jsdom
import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import codex from "@/test/fixtures/trace/codex.json";
import opencode from "@/test/fixtures/trace/opencode.json";
import { renderVi } from "@/test/render";

import type { RunMove } from "./log-model";
import type { Run, RunEvent } from "./queries";
import { RunNotes } from "./run-notes";
import { RunSessions } from "./run-sessions";
import { RunSpend } from "./run-spend";
import type { RunControls } from "./run-model";
import { RunTimeline } from "./run-timeline";
import { UsageMeter } from "./usage-meter";

/** The run page's timeline and usage card, as the side column and the head of the page show them. */

const run = {
  id: 12,
  state: "running",
  approval: "auto",
  runtime: "opencode",
  usage: null,
  queued_at: "2026-10-07T03:00:00Z",
  leased_at: "2026-10-07T03:00:01Z",
  started_at: "2026-10-07T03:00:09Z",
  waiting_since: null,
  parked_at: null,
  finished_at: null,
} as unknown as Run;

describe("UsageMeter", () => {
  it("adds up a running run's reports so far into the total, the bar and the rows, with the cost as reported", () => {
    renderVi(<UsageMeter run={run} events={opencode.events as RunEvent[]} />);
    const card = screen.getByTestId("run-usage");
    expect(card).toHaveAttribute("data-source", "events");
    expect(card).toHaveTextContent("đến giờ");
    expect(within(card).getByTestId("run-usage-total")).toHaveTextContent("378.932");
    expect(within(card).getByTestId("run-usage-cost")).toHaveTextContent("theo runtime báo");
    expect(within(card).getByRole("img")).toHaveAccessibleName("Đọc cache 74,9 phần trăm, input 25,1, output dưới 0,1, suy luận dưới 0,1");
    const rows = within(card).getByTestId("run-usage-rows");
    expect(rows).toHaveTextContent("Đọc cache283.77674,9%");
    // A part that rounds to 0.0 % says it is under 0.1 %.
    expect(rows).toHaveTextContent("Suy luận109dưới 0,1%");
    // The cost is said once, on its line: the note under the rows names the cache writes alone.
    expect(within(card).getByTestId("run-usage-note")).toHaveTextContent(/^Ghi cache 0\.$/);
  });

  it("says when the runtime reported no cost, and prefers the run's own usage once it ended", () => {
    const ended = { ...run, state: "done", runtime: "codex", usage: codex.usage } as unknown as Run;
    renderVi(<UsageMeter run={ended} events={[]} />);
    const card = screen.getByTestId("run-usage");
    expect(card).toHaveAttribute("data-source", "run");
    expect(card).toHaveTextContent("Codex CLI");
    expect(within(card).getByTestId("run-usage-total")).toHaveTextContent("125.228");
    expect(within(card).getByTestId("run-usage-cost")).toHaveTextContent("Runtime không báo chi phí");
  });

  it("is not there before the first report, nor when none came", () => {
    const first = renderVi(<UsageMeter run={run} events={[]} />);
    expect(screen.queryByTestId("run-usage")).toBeNull();
    first.unmount();
    renderVi(<UsageMeter run={{ ...run, state: "failed" } as Run} events={[]} />);
    expect(screen.queryByTestId("run-usage")).toBeNull();
  });
});

describe("RunSpend", () => {
  const tokens = (input: number, output: number, cacheRead = 0, cacheWrite = 0) => ({
    input,
    output,
    cache_read: cacheRead,
    cache_write: cacheWrite,
    cache_write_1h: 0,
    reasoning: 0,
    total: input + output + cacheRead + cacheWrite,
  });
  const spend = {
    tokens: tokens(30, 2000, 1_000_000, 5000),
    cost_usd: 1.25,
    reported_usd: 1.2,
    estimated_usd: 0.05,
    sessions: 2,
    updated_at: "2026-11-06T03:00:00Z",
    models: [
      { model: "claude-opus-5-5", tokens: tokens(20, 1900, 1_000_000, 5000), cost_usd: 1.2, reported_usd: 1.2, estimated_usd: null },
      { model: "claude-haiku-5-5", tokens: tokens(10, 100), cost_usd: 0.05, reported_usd: null, estimated_usd: 0.05 },
    ],
  };

  it("says what a running run spent so far by model, reported and estimated apart", () => {
    renderVi(<RunSpend run={{ state: "running", spend } as unknown as Run} />);
    const card = screen.getByTestId("run-spend");
    expect(within(card).getByTestId("run-spend-cost")).toHaveTextContent("1,25");
    expect(card).toHaveTextContent("runtime báo và ước tính");
    expect(card).toHaveTextContent("2 phiên");
    expect(within(card).getByTestId("run-spend-split")).toHaveTextContent("theo runtime báo");
    const models = within(card).getByTestId("run-spend-models").querySelectorAll("li");
    expect([...models].map((item) => item.getAttribute("data-model"))).toEqual(["claude-opus-5-5", "claude-haiku-5-5"]);
    expect(models[0]).toHaveTextContent("đọc cache 1.000.000");
    expect(models[1]).toHaveTextContent("ước tính theo giá niêm yết");
    expect(card).toHaveTextContent("đến giờ");
  });

  it("is not there before the hub took in a usage report", () => {
    renderVi(<RunSpend run={{ state: "running", spend: null } as unknown as Run} />);
    expect(screen.queryByTestId("run-spend")).toBeNull();
  });
});

describe("RunSessions", () => {
  const planRun = { id: 31, project: "demo", kind: "plan", state: "done", usage: null } as unknown as Run;

  it("lists the session of each step, with the run that ran it when it is another", () => {
    const usage = {
      input_tokens: 17,
      peak_context_tokens: 90_000,
      sessions: [
        { step: "1", session_id: "sess-aaaa-1111", run_id: 30, peak_context_tokens: 90_000, cache_read_input_tokens: 1_200_000 },
        { step: "2", session_id: "sess-bbbb-2222", run_id: 31, peak_context_tokens: null, cache_read_input_tokens: 400 },
      ],
      sessions_left_out: 2,
    };
    renderVi(
      <TooltipProvider>
        <RunSessions run={{ ...planRun, usage } as unknown as Run} />
      </TooltipProvider>,
    );
    const card = screen.getByTestId("run-step-sessions");
    expect(within(card).getByRole("heading", { name: "Phiên của từng bước" })).toBeInTheDocument();
    expect(within(card).getByTestId("run-step-sessions-status")).toHaveTextContent("4 phiên");
    const [first, second] = within(card).getAllByTestId("run-step-session");
    expect(first).toHaveTextContent("Bước 1");
    expect(first).toHaveTextContent("context đỉnh 90.000, đọc cache 1.200.000");
    expect(within(first).getByTestId("run-step-session-run")).toHaveAttribute("href", "/p/demo/runs/30");
    expect(second).toHaveTextContent("runtime không báo context đỉnh, đọc cache 400");
    expect(within(second).queryByTestId("run-step-session-run")).toBeNull();
    expect(card).toHaveTextContent("2 phiên trước đó không có trong danh sách này.");
  });

  it("says the list comes with the run's end while it runs", () => {
    renderVi(<RunSessions run={{ ...planRun, state: "running" } as Run} />);
    expect(screen.getByTestId("run-step-sessions-status")).toHaveTextContent(/^Có danh sách khi run kết thúc$/);
    expect(screen.getByTestId("run-step-sessions")).toHaveTextContent("Log ghi phiên của mỗi bước khi phiên bắt đầu.");
    expect(screen.queryAllByTestId("run-step-session")).toHaveLength(0);
  });
});

describe("RunTimeline", () => {
  const show = (value: Run, moves: RunMove[] = []) =>
    renderVi(
      <TooltipProvider>
        <RunTimeline run={value} moves={moves} />
      </TooltipProvider>,
    );
  const phase = (name: string) => screen.getAllByTestId("run-phase").find((node) => node.getAttribute("data-phase") === name)!;

  it("is an ordered list of the run's phases, the current one marked, with the time between them on the line", () => {
    show(run);
    const list = screen.getByRole("list", { name: "Các pha của run #12" });
    expect(within(list).getAllByTestId("run-phase").map((node) => node.getAttribute("data-phase"))).toEqual(["queued", "leased", "running", "verifying", "done"]);
    expect(phase("running")).toHaveAttribute("aria-current", "step");
    expect(phase("running")).toHaveAttribute("data-tone", "current");
    expect(within(phase("queued")).getByTestId("run-phase-gap")).toHaveTextContent("1 giây");
    expect(within(phase("leased")).getByTestId("run-phase-gap")).toHaveTextContent("8 giây");
    expect(within(phase("queued")).getByTestId("run-phase-time")).toHaveAttribute("dateTime", run.queued_at);
    expect(phase("verifying")).toHaveTextContent("chưa tới");
  });

  it("shows a waiting run's state since when, in attention, and a failed run where it stopped", () => {
    const first = show({ ...run, state: "waiting", waiting_since: "2026-10-07T03:05:00Z" } as Run);
    expect(phase("running")).toHaveAttribute("data-tone", "waiting");
    expect(within(phase("running")).getByTestId("run-phase-name")).toHaveTextContent("Chờ quyết định");
    expect(within(phase("running")).getByTestId("run-phase-time")).toHaveTextContent(/^từ /);
    first.unmount();

    show({ ...run, state: "failed", finished_at: "2026-10-07T03:20:09Z" } as Run, [
      { seq: 9, at: "2026-10-07T03:20:09Z", from: "running", to: "failed", actor: "worker", reason: null },
    ]);
    expect(phase("running")).toHaveAttribute("data-tone", "failed");
    expect(within(phase("running")).getByTestId("run-phase-name")).toHaveTextContent("Thất bại");
    expect(within(phase("leased")).getByTestId("run-phase-gap")).toHaveTextContent("20 phút");
    expect(phase("done")).toHaveTextContent("bỏ qua");
  });
});

describe("RunNotes", () => {
  const reader: RunControls = { owner: false, cancel: "none", takeover: "none", handback: "none", approve: false, rerun: false, message: false, followUp: false };
  const retry = {
    ...run,
    id: 13,
    state: "queued",
    attempt: 2,
    parent_run_id: 12,
    worker_id: null,
    pinned_worker_id: null,
    dispatched_by: "owner",
    cancel_requested_at: null,
    takeover_requested_at: null,
    handback_requested_at: null,
    steady_wait: { worker_id: 3, worker: "mac-mini", steady_at: "2026-10-07T03:02:00Z" },
  } as unknown as Run;
  const note = () => screen.queryByTestId("run-note-steady");

  it("says which worker a lost run's next attempt waits for to be steady, from when, and that others may take it", () => {
    renderVi(<RunNotes run={retry} controls={reader} />);
    expect(note()).toHaveTextContent(
      "Lần thử 2 đang chờ mac-mini ổn định lại, vì run #12 bị mất trên worker này: mac-mini chỉ nhận lần thử này khi heartbeat của nó đã đến đều trong 120 giây, không lần nào trễ quá 30 giây, tức là từ 10:02:00 nếu heartbeat vẫn đến đều. Worker khác nhận được run này thì nhận ngay.",
    );
  });

  it("says when the worker sends no heartbeat, and that a run pinned to it goes to no other", () => {
    const pinned = { ...retry, pinned_worker_id: 3, steady_wait: { worker_id: 3, worker: "mac-mini", steady_at: null } } as unknown as Run;
    renderVi(<RunNotes run={pinned} controls={reader} />);
    expect(note()).toHaveTextContent(/mà lúc này worker không gửi heartbeat nào\. Run này được ghim vào mac-mini, nên không worker nào khác nhận nó\.$/);
  });

  it("says nothing once the attempt is claimed, or when it waits for no worker", () => {
    const first = renderVi(<RunNotes run={{ ...retry, state: "leased" } as Run} controls={reader} />);
    expect(note()).toBeNull();
    first.unmount();
    renderVi(<RunNotes run={{ ...retry, steady_wait: null } as Run} controls={reader} />);
    expect(note()).toBeNull();
  });
});
