// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { describe, expect, it, vi } from "vitest";

import { renderVi } from "@/test/render";

import english from "../../../messages/en.json";

import { NotificationItem } from "./notification-item";
import type { Notification } from "./queries";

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
    expect(facts).toHaveTextContent("còn 2,5 GB trống, dưới mức dự trữ 10 GB.");
    expect(screen.queryByText(/its free disk is under the reserve/)).toBeNull();
    expect(screen.getByTestId("notification-link")).toHaveAttribute("href", "/workers/machines/lumen-build-1");
  });

  it("names one blocked worker, never all of them, and no 0 for a missing figure", () => {
    show(stopped({ machine: "lumen-build-1", hostname: "lumen-build-1", state: "no_runs_disk", worker_ids: [4, 7], free_gb: 18, reserve_gb: 20, blocked_worker_id: 4, blocked_workers: 1 }));
    const facts = screen.getByTestId("notice-machine-facts");
    expect(facts).toHaveTextContent("lumen-build-1 có 1 worker không nhận run.");
    expect(facts).toHaveTextContent("còn 18 GB trống, dưới mức dự trữ 20 GB.");
    expect(facts).not.toHaveTextContent("2 worker");
  });

  it("writes no figure when the disk figures are missing", () => {
    show(stopped({ machine: "lumen-build-1", hostname: "lumen-build-1", state: "no_runs_disk", worker_ids: [4], blocked_workers: 1 }));
    expect(screen.getByTestId("notice-machine-facts")).not.toHaveTextContent("0 GB");
  });

  it("says the hub closed the stop and claims no run was taken", () => {
    show(stopped({ machine: "lumen-build-1", hostname: "lumen-build-1", state: "recovered", worker_ids: [4] }));
    const facts = screen.getByTestId("notice-machine-facts");
    expect(facts).toHaveAttribute("data-state", "recovered");
    expect(facts).toHaveTextContent("Hub đã đóng đợt dừng của lumen-build-1 sau 60 phút không có trạng thái nào chặn run.");
  });

  it("writes the same facts in English", () => {
    render(
      <NextIntlClientProvider locale="en" messages={english} timeZone="UTC">
        <NotificationItem
          notification={stopped({ machine: "lumen-build-1", hostname: "lumen-build-1", state: "no_runs_disk", worker_ids: [4, 7], free_gb: 18, reserve_gb: 20, blocked_worker_id: 4, blocked_workers: 1 })}
          href={"/inbox" as never}
          selected={false}
          onOpenDecision={vi.fn()}
          onRead={vi.fn()}
          reading={false}
        />
      </NextIntlClientProvider>,
    );
    const facts = screen.getByTestId("notice-machine-facts");
    expect(facts).toHaveTextContent("lumen-build-1 has 1 worker that takes no run.");
    expect(facts).toHaveTextContent("One of them has 18 GB free, under its reserve of 20 GB.");
  });

  it("keeps the hub's body when its details are not a stop it knows", () => {
    show(stopped({ machine: "lumen-build-1", state: "a_state_of_later" }));
    expect(screen.queryByTestId("notice-machine-facts")).toBeNull();
    expect(screen.getByText(/its free disk is under the reserve/)).toBeInTheDocument();
  });
});
