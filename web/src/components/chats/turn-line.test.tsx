// @vitest-environment jsdom
import { act, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { MessageCardsProvider, type RunTraceProps } from "@/components/message-cards";
import type { ChatProgress, GroupMessage } from "@/lib/chats";
import { renderVi } from "@/test/render";

import { MessageLinks } from "./message-links";
import { MessageProgress } from "./message-progress";
import { TurnEnd } from "./turn-line";
import { type ChatTurn, endedTurn } from "./turn-model";

const NOW = Date.parse("2026-10-20T08:02:10Z");

const working = (overrides: Partial<ChatProgress> = {}): ChatProgress => ({
  message_id: 4,
  run_id: 21,
  handle: "reviewer",
  step: "working",
  worker: "studio",
  repo: null,
  since: "2026-10-20T08:01:00Z",
  started_at: "2026-10-20T08:00:00Z",
  last_event_at: "2026-10-20T08:02:00Z",
  activity: { intent: "test", object: "pytest -q" },
  ...overrides,
});

const turn = (overrides: Partial<ChatTurn> = {}): ChatTurn => ({
  run_id: 21,
  handle: "reviewer",
  state: "failed",
  started_at: "2026-10-20T08:00:00Z",
  finished_at: "2026-10-20T08:00:40Z",
  calls: 3,
  errors: 1,
  diffstat: null,
  error: "Rate limit",
  ...overrides,
});

const message = (author: GroupMessage["author"], value: ChatTurn | null) =>
  ({ id: 9, chat_id: 7, body: "Run #21 of @reviewer failed", author, mentions: [], turn: value }) as unknown as GroupMessage;

const HUB = { kind: "hub" } as GroupMessage["author"];
const AGENT = { kind: "agent", handle: "reviewer", project: "demo" } as GroupMessage["author"];

function Trace({ runId, active }: RunTraceProps) {
  return <p data-testid="fake-trace">{`trace ${runId} ${active}`}</p>;
}

function setVisibility(state: DocumentVisibilityState) {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
  document.dispatchEvent(new Event("visibilitychange"));
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
  vi.setSystemTime(NOW);
  setVisibility("visible");
});

afterEach(() => {
  vi.useRealTimers();
});

describe("turn line", () => {
  it("counts the working agent's clock from its start, not its step, and says what it does", () => {
    renderVi(<MessageProgress progress={[working()]} />);
    const line = screen.getByTestId("turn-line-text");
    expect(line).toHaveTextContent("reviewer đã làm 2m 10s: đang chạy test: pytest -q");
    expect(line.querySelector(".tabular-nums")).toHaveTextContent("2m 10s");
    act(() => vi.advanceTimersByTime(5_000));
    expect(line.querySelector(".tabular-nums")).toHaveTextContent("2m 15s");
  });

  it("stops the clock while the tab is hidden", () => {
    renderVi(<MessageProgress progress={[working()]} />);
    act(() => setVisibility("hidden"));
    act(() => vi.advanceTimersByTime(5_000));
    expect(screen.getByTestId("turn-line-text").querySelector(".tabular-nums")).not.toHaveTextContent("2m 15s");
  });

  it("hints that a working run wrote no event for long", () => {
    renderVi(<MessageProgress progress={[working({ last_event_at: "2026-10-20T07:20:00Z", started_at: "2026-10-20T07:00:00Z" })]} />);
    expect(screen.getByTestId("turn-line-quiet")).toBeInTheDocument();
  });

  it("opens the run's trace from Activity once the agent's project is known", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderVi(
      <MessageCardsProvider cards={{ cron: null, trace: Trace }}>
        <MessageProgress progress={[working()]} projectOf={() => "demo"} />
      </MessageCardsProvider>,
    );
    const button = screen.getByTestId("turn-activity");
    expect(button).toHaveAttribute("aria-expanded", "false");
    await user.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByTestId("fake-trace")).toHaveTextContent("trace 21 true");
  });

  it("draws only the hub's message of a failed, lost or stopped turn as an ended line", () => {
    expect(endedTurn(message(HUB, turn()))).not.toBeNull();
    expect(endedTurn(message(HUB, turn({ state: "cancelled" })))).not.toBeNull();
    expect(endedTurn(message(HUB, turn({ state: "done" })))).toBeNull();
    expect(endedTurn(message(AGENT, turn()))).toBeNull();
    expect(endedTurn(message(HUB, null))).toBeNull();
  });

  it("says in one line how long a failed turn ran and why", () => {
    renderVi(<TurnEnd turn={turn()} project="demo" />);
    expect(screen.getByTestId("turn-end")).toHaveTextContent("reviewer thất bại sau 40s: Rate limit");
  });

  it("shows no line for a done turn, and what it changed next to its pull requests", () => {
    const done = turn({ state: "done", error: null, diffstat: { files: 3, insertions: 42, deletions: 7 } });
    renderVi(<MessageLinks message={message(AGENT, done)} />);
    expect(screen.queryByTestId("turn-end")).toBeNull();
    expect(screen.getByTestId("message-diffstat")).toHaveTextContent("+42 -7");
  });

  it("shows no chip for a done turn that changed nothing", () => {
    renderVi(<MessageLinks message={message(AGENT, turn({ state: "done", error: null, diffstat: { files: 0, insertions: 0, deletions: 0 } }))} />);
    expect(screen.queryByTestId("message-diffstat")).toBeNull();
  });
});
