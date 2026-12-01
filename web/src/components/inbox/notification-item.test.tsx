// @vitest-environment jsdom
import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { renderVi } from "@/test/render";

import { NotificationItem } from "./notification-item";
import type { Notification } from "./queries";

/** A `run_failed` notice leads to the triage thread the hub opened, or to the run when it opened none. */

const notice = (link: string | null) =>
  ({
    id: 3,
    kind: "notice",
    notice_kind: "run_failed",
    title: "Run failed",
    body: "verify failed",
    project: "demo",
    run_id: 12,
    decision_id: null,
    proposal_id: null,
    link,
    read_at: null,
    created_at: "2026-10-19T03:00:00Z",
    details: null,
  }) as unknown as Notification;

function show(value: Notification) {
  return renderVi(<NotificationItem notification={value} href={"/inbox" as never} selected={false} onOpenDecision={vi.fn()} onRead={vi.fn()} reading={false} />);
}

describe("a run_failed notice", () => {
  it("links to the triage thread", () => {
    show(notice("/chats/5?message=9"));
    expect(screen.getByTestId("notification-run-link")).toHaveAttribute("href", "/chats/5?message=9");
  });

  it("links to the run when the hub opened no thread", () => {
    show(notice("/p/demo/runs/12"));
    expect(screen.getByTestId("notification-run-link")).toHaveAttribute("href", "/p/demo/runs/12");
  });
});

/** A `machine_stopped` notice says in the member's language why the machine takes no run and links to its page. */

const stopped = (details: Record<string, unknown> | null) =>
  ({
    ...notice("/workers/machines/lumen-build-1"),
    notice_kind: "machine_stopped",
    title: "Machine lumen-build-1 stopped taking runs",
    body: "Machine lumen-build-1 takes no run: its free disk is under the reserve. Its page says what to do.",
    run_id: null,
    project: null,
    details,
  }) as unknown as Notification;

describe("a machine_stopped notice", () => {
  it("writes the stop from its figures and links to the machine", () => {
    show(stopped({ machine: "lumen-build-1", hostname: "lumen-build-1", state: "no_runs_disk", worker_ids: [4, 7], free_gb: 2.5, reserve_gb: 10 }));
    const facts = screen.getByTestId("notice-machine-facts");
    expect(facts).toHaveAttribute("data-state", "no_runs_disk");
    expect(facts).toHaveTextContent("lumen-build-1 và 2 worker của nó không nhận run.");
    expect(facts).toHaveTextContent("Đĩa trống còn 2,5 GB, dưới mức dự trữ 10 GB.");
    expect(screen.queryByText(/its free disk is under the reserve/)).toBeNull();
    expect(screen.getByTestId("notification-link")).toHaveAttribute("href", "/workers/machines/lumen-build-1");
  });

  it("keeps the hub's body when its details are not a stop it knows", () => {
    show(stopped({ machine: "lumen-build-1", state: "a_state_of_later" }));
    expect(screen.queryByTestId("notice-machine-facts")).toBeNull();
    expect(screen.getByText(/its free disk is under the reserve/)).toBeInTheDocument();
  });
});
