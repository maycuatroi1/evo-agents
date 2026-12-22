// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";

import en from "../../../messages/en.json";
import vi_ from "../../../messages/vi.json";

import { runKey } from "./queries";
import { RunCrew } from "./run-crew";

let replies: Array<{ status: number; body: unknown }> = [];
let seen: string[] = [];

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async (request: Request) => {
        seen.push(new URL(request.url).pathname);
        const next = replies.length > 1 ? replies.shift()! : replies[0];
        return Response.json(next.body, { status: next.status });
      },
    }),
}));

vi.mock("next/navigation", () => ({ usePathname: () => "/runs", useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }) }));

const EMPTY = { asked_by: null, asked: [], trace: null, orchestrator_threads: [] };
const WAITING = {
  ...EMPTY,
  asked: [{ run_id: 7, project: "northwind", agent: "lumen-dev", goal: "Fix the thing", state: "waiting", at: "2026-12-01T00:00:00Z", needs_person: false, content_withheld: false, outcome: null, left: null }],
};
const NEEDING = { ...WAITING, asked: [{ ...WAITING.asked[0], needs_person: true }] };
const WITHHELD = { ...WAITING, asked: [{ ...WAITING.asked[0], goal: null, content_withheld: true }] };
const DONE = { ...WAITING, asked: [{ ...WAITING.asked[0], state: "done", needs_person: false }] };
const PARENT_NEEDING = { ...EMPTY, asked_by: { ...WAITING.asked[0], run_id: 2, needs_person: true } };
const DOWN = { status: 503, body: { error: "unavailable", message: "raw upstream text" } };
const ok = (body: unknown) => ({ status: 200, body });

const LOCALES: Array<["en" | "vi", typeof en]> = [
  ["en", en],
  ["vi", vi_ as typeof en],
];

type Run = { project: string; id: number };

function mount(locale: "en" | "vi", messages: typeof en, run: Run) {
  const client = new QueryClient();
  const tree = (current: Run) => (
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale={locale} messages={messages}>
        <RunCrew run={current} />
      </NextIntlClientProvider>
    </QueryClientProvider>
  );
  const view = render(tree(run));
  return { client, rerun: (next: Run) => view.rerender(tree(next)) };
}

beforeEach(() => {
  replies = [];
  seen = [];
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const settle = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

describe.each(LOCALES)("the crew card in %s", (name, messages) => {
  const RUN = { project: "northwind", id: 3 };
  const text = (key: string) => (messages.runs.detail.crew as Record<string, string>)[key];

  it("hides a valid empty crew", async () => {
    replies = [ok(EMPTY)];
    mount(name, messages, RUN);
    await waitFor(() => expect(seen).toHaveLength(1));
    expect(screen.queryByTestId("run-crew")).toBeNull();
    expect(screen.queryByTestId("run-crew-error")).toBeNull();
  });

  it("shows a notice with a retry, not a blank, when the first read fails", async () => {
    replies = [DOWN];
    mount(name, messages, RUN);
    const notice = await screen.findByTestId("run-crew-error");
    expect(notice).toHaveAttribute("role", "alert");
    expect(notice).toHaveTextContent(text("loadFailed"));
    expect(notice).not.toHaveTextContent("raw upstream text");
    expect(screen.queryByTestId("run-crew-row")).toBeNull();
  });

  it("shows a crew read now as a plain list", async () => {
    replies = [ok(WAITING)];
    mount(name, messages, RUN);
    const row = await screen.findByTestId("run-crew-row");
    expect(row).toHaveAttribute("data-state", "waiting");
    expect(screen.getByTestId("run-crew")).not.toHaveAttribute("data-stale");
    expect(screen.queryByTestId("run-crew-stale")).toBeNull();
    expect(row).toHaveTextContent(text("state").replace("{state}", "waiting"));
  });

  it("marks a crew kept after a failed refetch as the last read and drops the live state", async () => {
    replies = [ok(WAITING), DOWN];
    const { client } = mount(name, messages, RUN);
    await screen.findByTestId("run-crew-row");
    await client.refetchQueries({ queryKey: ["projects", RUN.project, "runs", RUN.id, "crew"] });
    const note = await screen.findByTestId("run-crew-stale");
    expect(note).toHaveAttribute("role", "status");
    expect(note).toHaveTextContent(text("stale"));
    expect(screen.getByTestId("run-crew")).toHaveAttribute("data-stale", "true");
    const row = screen.getByTestId("run-crew-row");
    expect(row).toHaveTextContent(text("lastRead"));
    expect(row).not.toHaveTextContent("waiting");
  });

  it("reads once per click on retry and shows the crew after a success", async () => {
    replies = [DOWN, ok(WAITING)];
    mount(name, messages, RUN);
    fireEvent.click(await screen.findByTestId("run-crew-retry"));
    await screen.findByTestId("run-crew-row");
    expect(seen).toHaveLength(2);
    expect(screen.queryByTestId("run-crew-error")).toBeNull();
    expect(screen.queryByTestId("run-crew-stale")).toBeNull();
  });

  it.each([401, 403, 404])("shows no stale names when a %i follows a read", async (status) => {
    replies = [ok(WAITING), { status, body: { error: "refused", message: "no" } }];
    const { client } = mount(name, messages, RUN);
    await screen.findByTestId("run-crew-row");
    await client.refetchQueries({ queryKey: ["projects", RUN.project, "runs", RUN.id, "crew"] });
    await waitFor(() => expect(screen.queryByTestId("run-crew")).toBeNull());
    expect(screen.queryByTestId("run-crew-error")).toBeNull();
    expect(screen.queryByText("Fix the thing")).toBeNull();
  });

  it("does not show the needs-person signal as current when the crew is kept after a failed refetch", async () => {
    replies = [ok(NEEDING), DOWN];
    const { client } = mount(name, messages, RUN);
    const row = await screen.findByTestId("run-crew-row");
    expect(row).toHaveTextContent(text("needsPerson"));
    await client.refetchQueries({ queryKey: ["projects", RUN.project, "runs", RUN.id, "crew"] });
    await screen.findByTestId("run-crew-stale");
    expect(screen.getByTestId("run-crew-row")).not.toHaveTextContent(text("needsPerson"));
    expect(screen.getByTestId("run-crew-row")).toHaveTextContent(text("lastRead"));
  });

  it("shows the notice with a retry when a refetch fails after a valid empty crew", async () => {
    replies = [ok(EMPTY), DOWN, ok(WAITING)];
    const { client } = mount(name, messages, RUN);
    await waitFor(() => expect(seen).toHaveLength(1));
    expect(screen.queryByTestId("run-crew")).toBeNull();
    await client.refetchQueries({ queryKey: ["projects", RUN.project, "runs", RUN.id, "crew"] });
    const notice = await screen.findByTestId("run-crew-error");
    expect(notice).toHaveTextContent(text("loadFailed"));
    fireEvent.click(screen.getByTestId("run-crew-retry"));
    await screen.findByTestId("run-crew-row");
    expect(screen.queryByTestId("run-crew-error")).toBeNull();
    expect(screen.queryByTestId("run-crew-stale")).toBeNull();
  });

  it("clears the stale mark and shows fresh data after a retry", async () => {
    replies = [ok(NEEDING), DOWN, ok({ ...WAITING, asked: [{ ...WAITING.asked[0], goal: "Fresh goal" }] })];
    const { client } = mount(name, messages, RUN);
    await screen.findByTestId("run-crew-row");
    await client.refetchQueries({ queryKey: ["projects", RUN.project, "runs", RUN.id, "crew"] });
    fireEvent.click(await screen.findByTestId("run-crew-retry"));
    await screen.findByText("Fresh goal");
    expect(screen.queryByTestId("run-crew-stale")).toBeNull();
    expect(screen.getByTestId("run-crew")).not.toHaveAttribute("data-stale");
    expect(screen.getByTestId("run-crew-row")).not.toHaveTextContent(text("needsPerson"));
  });

  it.each([401, 403, 404])("shows nothing for a %i on the first read", async (status) => {
    replies = [{ status, body: { error: "refused", message: "no" } }];
    mount(name, messages, RUN);
    await waitFor(() => expect(seen).toHaveLength(1));
    expect(screen.queryByTestId("run-crew")).toBeNull();
    expect(screen.queryByTestId("run-crew-error")).toBeNull();
  });

  it("keeps a withheld item withheld", async () => {
    replies = [ok(WITHHELD)];
    mount(name, messages, RUN);
    expect(await screen.findByTestId("run-crew-row")).toHaveTextContent(text("withheld"));
  });

  it("carries no old crew to another run", async () => {
    replies = [ok(WAITING), DOWN];
    const { rerun } = mount(name, messages, RUN);
    await screen.findByTestId("run-crew-row");
    rerun({ project: "northwind", id: 4 });
    await screen.findByTestId("run-crew-error");
    expect(screen.queryByTestId("run-crew-row")).toBeNull();
    expect(screen.queryByTestId("run-crew-stale")).toBeNull();
    expect(seen).toEqual(["/v1/projects/northwind/runs/3/crew", "/v1/projects/northwind/runs/4/crew"]);
  });

  describe.each([
    ["a child", NEEDING],
    ["the parent", PARENT_NEEDING],
  ])("when %s needed a person at the last read", (_who, shown) => {
    const FOLLOWING = [
      ["done", ok(DONE)],
      ["403", { status: 403, body: { error: "refused", message: "no" } }],
      ["503", DOWN],
    ] as const;
    const crewKey = ["projects", "northwind", "runs", 3, "crew"];

    it.each(FOLLOWING)("stops presenting it as current once it is older than 15 s, then reads once per click (%s next)", async (kind, next) => {
      const logged = vi.spyOn(console, "error").mockImplementation(() => undefined);
      vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
      replies = [ok(shown), next];
      const { client, rerun } = mount(name, messages, { project: "northwind", id: 3 });
      await settle(0);
      expect(screen.getByTestId("run-crew-row")).toHaveTextContent(text("needsPerson"));
      expect(screen.queryByTestId("run-crew-historical")).toBeNull();
      expect(seen).toHaveLength(1);

      await settle(14_990);
      expect(screen.getByTestId("run-crew-row")).toHaveTextContent(text("needsPerson"));

      for (const age of [15_010, 60_000]) {
        await settle(age - (age === 15_010 ? 14_990 : 15_010));
        await act(() => client.invalidateQueries({ queryKey: runKey("northwind", 3) }));
        rerun({ project: "northwind", id: 3 });
        const row = screen.getByTestId("run-crew-row");
        expect(row).not.toHaveTextContent(text("needsPerson"));
        expect(row).toHaveTextContent(text("neededThen"));
        const note = screen.getByTestId("run-crew-historical");
        expect(note).toHaveAttribute("role", "status");
        const [before, after] = text("neededAtRead").split("{ago}");
        const at = note.querySelector("time");
        expect(at).not.toBeNull();
        expect(at).toHaveAttribute("datetime", new Date(client.getQueryState(crewKey)!.dataUpdatedAt).toISOString());
        expect(at!.textContent?.trim()).not.toBe("");
        expect(note.querySelectorAll("time")).toHaveLength(1);
        expect((at!.parentElement!.textContent ?? "").replace(/\s+/g, " ").trim()).toBe(`${before}${at!.textContent}${after}`);
        expect(at!.parentElement!.textContent).not.toMatch(/,\s*,/);
        expect(logged).not.toHaveBeenCalledWith(expect.stringContaining("Functions are not valid as a React child"));
        expect(screen.queryByTestId("run-crew-error")).toBeNull();
        expect(seen).toHaveLength(1);
      }

      fireEvent.click(screen.getByTestId("run-crew-reread"));
      await settle(0);
      expect(seen).toHaveLength(2);
      expect(client.getQueryState(crewKey)?.fetchStatus).toBe("idle");
      if (kind === "done") {
        expect(screen.getByTestId("run-crew-row")).toHaveTextContent("done");
        expect(screen.queryByTestId("run-crew-historical")).toBeNull();
      } else if (kind === "403") {
        expect(screen.queryByTestId("run-crew")).toBeNull();
      } else {
        expect(screen.getByTestId("run-crew-stale")).toBeInTheDocument();
        expect(screen.queryByTestId("run-crew-historical")).toBeNull();
        expect(screen.getByTestId("run-crew-row")).not.toHaveTextContent(text("needsPerson"));
      }
      await settle(60_000);
      expect(seen).toHaveLength(2);
    });
  });

  it("does not mark a crew that needs no person as historical", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    replies = [ok(WAITING)];
    mount(name, messages, { project: "northwind", id: 3 });
    await settle(60_000);
    expect(screen.queryByTestId("run-crew-historical")).toBeNull();
    expect(screen.getByTestId("run-crew-row")).toHaveTextContent(text("state").replace("{state}", "waiting"));
    expect(seen).toHaveLength(1);
  });
});
