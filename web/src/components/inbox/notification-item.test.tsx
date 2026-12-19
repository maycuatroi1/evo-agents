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
  it("writes a stored notice without the blocked figures and links to the machine", () => {
    show(stopped({ machine: "lumen-build-1", hostname: "lumen-build-1", state: "no_runs_disk", worker_ids: [4, 7], free_gb: 2.5, reserve_gb: 10 }));
    const facts = screen.getByTestId("notice-machine-facts");
    expect(facts).toHaveAttribute("data-state", "no_runs_disk");
    expect(facts).toHaveTextContent("Một worker trên lumen-build-1 không nhận run vì thiếu đĩa trống.");
    expect(facts).not.toHaveTextContent("GB");
    expect(facts).not.toHaveTextContent("2 worker của nó");
    expect(screen.queryByText(/its free disk is under the reserve/)).toBeNull();
    expect(screen.getByTestId("notification-link")).toHaveAttribute("href", "/workers/machines/lumen-build-1");
  });

  const blocked = (more: Record<string, unknown>) =>
    stopped({ machine: "lumen-build-1", hostname: "lumen-build-1", state: "no_runs_disk", worker_ids: [4, 7], blocked_worker_id: 4, ...more });

  it("names one blocked worker under its reserve and never says the whole machine stopped", () => {
    show(blocked({ free_gb: 18, reserve_gb: 20, resume_gb: 25, blocked_by: "reserve", blocked_workers: 1, live_workers: 2 }));
    const facts = screen.getByTestId("notice-machine-facts");
    expect(facts).toHaveTextContent("1 trong 2 worker đang online của lumen-build-1 không nhận run. Các worker còn lại có thể nhận run.");
    expect(facts).toHaveTextContent("còn 18 GB trống, dưới mức dự trữ 20 GB.");
    expect(facts).not.toHaveTextContent("và 2 worker của nó");
  });

  it("states the resume threshold for a worker held by its headroom", () => {
    show(blocked({ free_gb: 23, reserve_gb: 20, resume_gb: 25, blocked_by: "resume", blocked_workers: 1, live_workers: 2 }));
    const facts = screen.getByTestId("notice-machine-facts");
    expect(facts).toHaveTextContent("còn 23 GB trống; nó nhận run lại từ 25 GB, tức mức dự trữ 20 GB cộng khoảng đệm.");
    expect(facts).not.toHaveTextContent("dưới mức dự trữ");
  });

  it("says the machine takes no run when every worker is blocked", () => {
    show(blocked({ free_gb: 18, reserve_gb: 20, resume_gb: 25, blocked_by: "reserve", blocked_workers: 2, live_workers: 2 }));
    expect(screen.getByTestId("notice-machine-facts")).toHaveTextContent("lumen-build-1 và 2 worker của nó không nhận run.");
  });

  it("does not say the others take runs when their only peer is offline", () => {
    show(blocked({ free_gb: 18, reserve_gb: 20, resume_gb: 25, blocked_by: "reserve", blocked_workers: 1, live_workers: 1 }));
    const facts = screen.getByTestId("notice-machine-facts");
    expect(facts).not.toHaveTextContent("Các worker còn lại có thể nhận run");
    expect(facts).not.toHaveTextContent("trong 2");
  });

  it("writes no figure when the disk figures are missing", () => {
    show(blocked({ blocked_workers: 1 }));
    expect(screen.getByTestId("notice-machine-facts")).not.toHaveTextContent("GB");
  });

  it("says the hub closed the stop and claims no run was taken", () => {
    show(stopped({ machine: "lumen-build-1", hostname: "lumen-build-1", state: "recovered", worker_ids: [4] }));
    const facts = screen.getByTestId("notice-machine-facts");
    expect(facts).toHaveAttribute("data-state", "recovered");
    expect(facts).toHaveTextContent("Hub đã đóng đợt dừng của lumen-build-1 sau 60 phút không có trạng thái nào chặn run.");
  });

  it.each([
    [{ free_gb: 18, reserve_gb: 20, resume_gb: 25, blocked_by: "reserve", blocked_workers: 1, live_workers: 2 }, "1 of the 2 live workers on lumen-build-1 take no run. The others may take runs.", "One of them has 18 GB free, under its reserve of 20 GB."],
    [{ free_gb: 23, reserve_gb: 20, resume_gb: 25, blocked_by: "resume", blocked_workers: 1, live_workers: 2 }, "1 of the 2 live workers on lumen-build-1 take no run. The others may take runs.", "One of them has 23 GB free; it takes runs again from 25 GB, its reserve of 20 GB plus headroom."],
    [{ free_gb: 18, reserve_gb: 20, resume_gb: 25, blocked_by: "reserve", blocked_workers: 2, live_workers: 2 }, "lumen-build-1 and its 2 workers take no run.", "under its reserve of 20 GB."],
    [{}, "A worker on lumen-build-1 takes no run for want of free disk.", "for want of free disk"],
  ])("writes the same facts in English", (more, lead, why) => {
    render(
      <NextIntlClientProvider locale="en" messages={english} timeZone="UTC">
        <NotificationItem
          notification={stopped({ machine: "lumen-build-1", hostname: "lumen-build-1", state: "no_runs_disk", worker_ids: [4, 7], ...more })}
          href={"/inbox" as never}
          selected={false}
          onOpenDecision={vi.fn()}
          onRead={vi.fn()}
          reading={false}
        />
      </NextIntlClientProvider>,
    );
    const facts = screen.getByTestId("notice-machine-facts");
    expect(facts).toHaveTextContent(lead);
    expect(facts).toHaveTextContent(why);
  });

  it("keeps the hub's body when its details are not a stop it knows", () => {
    show(stopped({ machine: "lumen-build-1", state: "a_state_of_later" }));
    expect(screen.queryByTestId("notice-machine-facts")).toBeNull();
    expect(screen.getByText(/its free disk is under the reserve/)).toBeInTheDocument();
  });
});
