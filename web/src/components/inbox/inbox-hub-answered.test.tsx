// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import { queryKeys } from "@/lib/queries";
import { renderVi } from "@/test/render";

import { DecisionCard } from "./decision-view";
import { InboxHubAnswered } from "./inbox-hub-answered";
import type { Decision } from "./queries";

const api = vi.hoisted(() => ({ seen: [] as { url: string; method: string; body: string }[], list: [] as unknown[] }));

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async (request) => {
        api.seen.push({ url: request.url, method: request.method, body: await request.clone().text() });
        if (request.url.endsWith("/v1/auth/web/csrf")) return Response.json({ csrf: "csrf-1", header: "X-Evo-CSRF" });
        if (request.method === "GET" && request.url.includes("/decisions?")) return Response.json({ decisions: api.list, total: api.list.length, limit: 50, offset: 0 });
        return Response.json({ ...(api.list[0] as object), state: "answered", reversed_at: "2026-10-05T08:00:00Z", answered_via: null, answered_by: "octo", answer_option: "keep" });
      },
    }),
}));

vi.mock("next/navigation", () => ({ usePathname: () => "/inbox" }));

const OPTIONS = [
  { key: "ship", label: "Ship it", description: null, recommended: true, waits: false, ends_run: false },
  { key: "keep", label: "Keep it as is", description: null, recommended: false, waits: false, ends_run: false },
  { key: "later", label: "Ask me later", description: null, recommended: false, waits: true, ends_run: false },
];

const HUB_ANSWER: Decision = {
  id: 31,
  project: "northwind",
  run_id: 90,
  run_state: "done",
  plan_id: null,
  step_key: null,
  category: "architecture",
  question: "Split the billing module?",
  context: null,
  options: OPTIONS,
  recommended: "ship",
  state: "answered",
  owner: "octo",
  asked_of: "octo",
  answer_option: "ship",
  answer_text: null,
  answered_by: null,
  answered_via: "autopilot",
  answer_run_id: 90,
  asked_at: "2026-10-05T06:00:00Z",
  answered_at: "2026-10-05T07:00:00Z",
  delivered_at: null,
  reversed_at: null,
  rule_id: null,
  label_given: false,
} as unknown as Decision;

function setup(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity }, mutations: { retry: false } } });
  client.setQueryData(queryKeys.whoami, { login: "octo", admin: false, token: {}, grants: [{ project: "northwind", role: "writer", max_level: "internal" }] });
  client.setQueryData(queryKeys.projects, [{ name: "northwind" }]);
  return renderVi(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", ResizeObserverStub);
  api.seen.length = 0;
  api.list = [HUB_ANSWER];
});

describe("the Inbox group of answers the hub gave", () => {
  it("lists an autopilot answer and reverses it with the option chosen, never the one the hub chose or one that waits", async () => {
    setup(<InboxHubAnswered href={(id) => `/inbox?decision=${id}` as never} selected={null} onOpen={() => {}} />);
    const row = await screen.findByTestId("inbox-hub-answer");
    expect(within(row).getByTestId("inbox-hub-answer-source")).toHaveTextContent("Autopilot");
    await userEvent.click(within(row).getByTestId("inbox-hub-undo"));
    const items = await screen.findAllByTestId("inbox-hub-undo-option");
    expect(items.map((item) => item.getAttribute("data-key"))).toEqual(["keep"]);
    await userEvent.click(items[0]);
    await waitFor(() => expect(api.seen.some((call) => call.method === "POST" && call.url.endsWith("/decisions/31/reverse"))).toBe(true));
    expect(JSON.parse(api.seen.find((call) => call.url.endsWith("/reverse"))?.body ?? "{}")).toEqual({ option: "keep" });
  });

  it("lists the answers of a precedent and of the Orchestrator with their source, and reverses the Orchestrator's", async () => {
    api.list = [
      { ...HUB_ANSWER, id: 35, answered_via: "precedent", precedent_id: 12, answered_at: "2026-10-05T07:30:00Z" },
      { ...HUB_ANSWER, id: 36, answered_via: "orchestrator", answer_option: "keep" },
    ];
    setup(<InboxHubAnswered href={(id) => `/inbox?decision=${id}` as never} selected={null} onOpen={() => {}} />);
    const rows = await screen.findAllByTestId("inbox-hub-answer");
    expect(rows.map((row) => row.getAttribute("data-via"))).toEqual(["precedent", "orchestrator"]);
    expect(within(rows[0]).getByTestId("inbox-hub-answer-source")).toHaveTextContent("12");
    expect(within(rows[1]).getByTestId("inbox-hub-answer-source")).toHaveTextContent("Orchestrator");
    await userEvent.click(within(rows[1]).getByTestId("inbox-hub-undo"));
    const items = await screen.findAllByTestId("inbox-hub-undo-option");
    expect(items.map((item) => item.getAttribute("data-key"))).toEqual(["ship"]);
    await userEvent.click(items[0]);
    await waitFor(() => expect(api.seen.some((call) => call.method === "POST" && call.url.endsWith("/decisions/36/reverse"))).toBe(true));
  });

  it("leaves out a reversed answer, a person's own and one asked of someone else", async () => {
    api.list = [
      { ...HUB_ANSWER, id: 32, reversed_at: "2026-10-05T08:00:00Z" },
      { ...HUB_ANSWER, id: 33, answered_via: null, answered_by: "octo" },
      { ...HUB_ANSWER, id: 34, asked_of: "lumen-admin", owner: "lumen-admin" },
    ];
    setup(<InboxHubAnswered href={(id) => `/inbox?decision=${id}` as never} selected={null} onOpen={() => {}} />);
    await waitFor(() => expect(api.seen.some((call) => call.url.includes("/decisions?"))).toBe(true));
    expect(screen.queryByTestId("inbox-hub-answered")).toBeNull();
  });
});

describe("the answer form's rule choice", () => {
  const OPEN = { ...HUB_ANSWER, id: 40, state: "open", answered_via: null, answer_option: null, answered_at: null, run_state: "parked" } as unknown as Decision;

  it("sends as_rule once the person switches it on, and only for a decision a rule may answer", async () => {
    setup(<DecisionCard decision={OPEN} where="inbox" />);
    const choice = await screen.findByTestId("decision-as-rule");
    await userEvent.click(within(choice).getByRole("checkbox"));
    await userEvent.click(screen.getByTestId("decision-send"));
    await waitFor(() => expect(api.seen.some((call) => call.url.endsWith("/decisions/40/answer"))).toBe(true));
    expect(JSON.parse(api.seen.find((call) => call.url.endsWith("/answer"))?.body ?? "{}")).toEqual({ option: "ship", as_rule: true });
  });

  it("offers no rule for a deploy", async () => {
    setup(<DecisionCard decision={{ ...OPEN, category: "deploy" } as Decision} where="inbox" />);
    await screen.findByTestId("decision-form");
    expect(screen.queryByTestId("decision-as-rule")).toBeNull();
  });
});

describe("the decision page", () => {
  it("names the hub and the source of its answer", async () => {
    setup(<DecisionCard decision={HUB_ANSWER} where="inbox" />);
    expect(await screen.findByTestId("decision-by-hub")).toBeInTheDocument();
    expect(screen.getByTestId("decision-answer-via")).toHaveAttribute("data-via", "autopilot");
  });

  it("names the Orchestrator and the precedent that answered", async () => {
    const { unmount } = setup(<DecisionCard decision={{ ...HUB_ANSWER, answered_via: "orchestrator" } as Decision} where="inbox" />);
    expect(await screen.findByTestId("decision-by-hub")).toHaveTextContent("Orchestrator");
    expect(screen.getByTestId("decision-answer-via")).toHaveAttribute("data-via", "orchestrator");
    unmount();
    setup(<DecisionCard decision={{ ...HUB_ANSWER, answered_via: "precedent", precedent_id: 12 } as Decision} where="inbox" />);
    expect(await screen.findByTestId("decision-answer-via")).toHaveTextContent("#12");
  });

  it("shows why only the owner can answer an open question", async () => {
    const open = { ...HUB_ANSWER, id: 41, state: "open", answered_via: null, answer_option: null, answered_at: null, run_state: "parked", owner_only: "money" } as unknown as Decision;
    setup(<DecisionCard decision={open} where="inbox" />);
    const reason = await screen.findByTestId("decision-owner-only");
    expect(reason).toHaveAttribute("data-reason", "money");
    expect(reason).toHaveTextContent("tiền");
  });

  it("names the rule that answered", async () => {
    setup(<DecisionCard decision={{ ...HUB_ANSWER, answered_via: "rule", rule_id: 5 } as Decision} where="inbox" />);
    expect(await screen.findByTestId("decision-answer-via")).toHaveTextContent("5");
  });
});
