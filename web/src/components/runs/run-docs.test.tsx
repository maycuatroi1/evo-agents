// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { useContext } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { OpenDocContext } from "@/components/data/doc-buttons";
import { createApiClient } from "@/lib/api/client";
import { docVersionKeys } from "@/lib/doc-versions";

import en from "../../../messages/en.json";
import vi_ from "../../../messages/vi.json";

import { RunDocs } from "./run-docs";

type Reply = { status: number; body: unknown };

let replies: Record<number, Reply[]> = {};
let seen: Record<number, number> = {};

const api = () =>
  createApiClient({
    baseUrl: "http://hub.test",
    fetch: async (request: Request) => {
      const run = Number(/\/runs\/(\d+)\/doc-versions$/.exec(new URL(request.url).pathname)?.[1]);
      seen[run] = (seen[run] ?? 0) + 1;
      const queue = replies[run] ?? [];
      const next = queue.length > 1 ? queue.shift()! : queue[0];
      if (next === undefined) return new Promise<Response>(() => undefined);
      return Response.json(next.body, { status: next.status });
    },
  });

const texts: Record<string, string> = {};

const version = (id: number, runId: number, seq: number, text: string) => {
  texts[`/c/${id}`] = text;
  return {
    source: "sent",
    id,
    name: "deploy.yaml",
    media_type: "application/yaml",
    viewer: "text",
    size: text.length,
    sha256: "e".repeat(64),
    caption: null,
    created_at: `2026-10-07T03:0${seq}:00Z`,
    url: `/c/${id}`,
    message_id: null,
    seq,
    thread_root_id: null,
    run_id: runId,
    author: null,
  };
};

const ok = (...versions: unknown[]) => ({ status: 200, body: { key: "deploy.yaml", versions } });
const down = (status: number): Reply => ({ status, body: { error: "unavailable", message: "raw upstream text" } });
const EMPTY = ok();

const LOCALES: Array<["en" | "vi", typeof en]> = [
  ["en", en],
  ["vi", vi_ as typeof en],
];

const SLOW = { timeout: 6000 };

vi.setConfig({ testTimeout: 20000 });

function Opener() {
  const open = useContext(OpenDocContext);
  return (
    <button type="button" onClick={() => open?.("deploy.yaml")}>
      open
    </button>
  );
}

type Props = { project: string; runIds: number[] };

async function mount(locale: "en" | "vi", messages: typeof en, props: Props = { project: "demo", runIds: [41, 44] }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const tree = (current: Props) => (
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale={locale} messages={messages} timeZone="UTC">
        <RunDocs project={current.project} runIds={current.runIds} live={false} title="Run" api={api}>
          <Opener />
        </RunDocs>
      </NextIntlClientProvider>
    </QueryClientProvider>
  );
  const view = render(tree(props));
  fireEvent.click(screen.getByText("open"));
  await screen.findByTestId("doc-panel");
  return { client, rerun: (next: Props) => view.rerender(tree(next)) };
}

const refetch = (client: QueryClient, run: number) => client.refetchQueries({ queryKey: docVersionKeys.run("demo", run, "deploy.yaml") });

beforeEach(() => {
  replies = {};
  seen = {};
  vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(texts[url] ?? "")));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe.each(LOCALES)("the document panel of a run in %s", (locale, messages) => {
  const doc = messages.chats.doc;
  const V1 = version(1, 41, 1, "replicas: 2\n");
  const V2 = version(2, 41, 2, "replicas: 3\n");
  const V3 = version(3, 44, 3, "replicas: 4\n");

  it("keeps the message for a valid empty history", async () => {
    replies = { 41: [EMPTY], 44: [EMPTY] };
    await mount(locale, messages);
    expect(await screen.findByText(doc.gone)).toBeInTheDocument();
    expect(screen.queryByTestId("doc-history-failed")).toBeNull();
    expect(screen.queryByTestId("doc-history-partial")).toBeNull();
  });

  it("says the history could not be read, not that it is empty, when no source answered", async () => {
    replies = { 41: [down(503)], 44: [down(503)] };
    await mount(locale, messages);
    const notice = await screen.findByTestId("doc-history-failed", {}, SLOW);
    expect(notice).toHaveAttribute("role", "alert");
    expect(notice).toHaveTextContent(doc.historyFailed);
    expect(notice).not.toHaveTextContent("raw upstream text");
    expect(screen.queryByText(doc.gone)).toBeNull();
  });

  it("tells one source that failed after the other answered empty from an empty history", async () => {
    replies = { 41: [EMPTY], 44: [down(503)] };
    await mount(locale, messages);
    expect(await screen.findByTestId("doc-history-failed", {}, SLOW)).toHaveTextContent(doc.historyFailed);
    expect(screen.queryByText(doc.gone)).toBeNull();
  });

  it("keeps the versions that loaded and marks the list incomplete when one source failed", async () => {
    replies = { 41: [ok(V1)], 44: [down(503)] };
    await mount(locale, messages);
    const notice = await screen.findByTestId("doc-history-partial", {}, SLOW);
    expect(notice).toHaveTextContent(doc.historyPartial);
    expect(notice).not.toHaveTextContent("raw upstream text");
    expect(within(screen.getByTestId("doc-version")).getAllByRole("option")).toHaveLength(1);
    expect(await screen.findByTestId("doc-text")).toHaveTextContent("replicas: 2");
  });

  it("shows no notice when the other source answered empty", async () => {
    replies = { 41: [ok(V1)], 44: [EMPTY] };
    await mount(locale, messages);
    expect(await screen.findByTestId("doc-text")).toHaveTextContent("replicas: 2");
    expect(screen.queryByTestId("doc-history-partial")).toBeNull();
    expect(screen.queryByTestId("doc-history-failed")).toBeNull();
  });

  it("does not claim a comparison of the latest versions while the list is incomplete", async () => {
    replies = { 41: [ok(V1, V2)], 44: [down(503)] };
    await mount(locale, messages);
    await screen.findByTestId("doc-history-partial", {}, SLOW);
    expect(screen.getByTestId("doc-panel")).toHaveAttribute("data-mode", "read");
    expect(screen.queryByTestId("doc-diff")).toBeNull();
    expect(await screen.findByTestId("doc-text")).toHaveTextContent("replicas: 3");
  });

  it("compares the two latest versions when every source answered", async () => {
    replies = { 41: [ok(V1, V2)], 44: [EMPTY] };
    await mount(locale, messages);
    await screen.findByTestId("doc-diff");
    expect(screen.getByTestId("doc-panel")).toHaveAttribute("data-mode", "lines");
  });

  it("shows loading, not an error, while the sources have not answered", async () => {
    replies = {};
    await mount(locale, messages);
    expect(await screen.findByText(doc.loading)).toBeInTheDocument();
    expect(screen.queryByTestId("doc-history-failed")).toBeNull();
    expect(screen.queryByText(doc.gone)).toBeNull();
  });

  it("retries only the failed source, once per click, and shows the versions after a success", async () => {
    replies = { 41: [ok(V1)], 44: [down(503), down(503), ok(V3)] };
    await mount(locale, messages);
    await screen.findByTestId("doc-history-partial", {}, SLOW);
    expect(seen).toEqual({ 41: 1, 44: 2 });
    fireEvent.click(screen.getByTestId("doc-history-retry"));
    await waitFor(() => expect(screen.queryByTestId("doc-history-partial")).toBeNull(), SLOW);
    expect(seen).toEqual({ 41: 1, 44: 3 });
    expect(within(screen.getByTestId("doc-version")).getAllByRole("option")).toHaveLength(2);
  });

  it("retries a history that never loaded and shows the document after a success", async () => {
    replies = { 41: [down(503), down(503), ok(V1)], 44: [down(503), down(503), ok(V3)] };
    await mount(locale, messages);
    fireEvent.click(await screen.findByTestId("doc-history-retry", {}, SLOW));
    expect(await screen.findByTestId("doc-panel")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId("doc-history-failed")).toBeNull(), SLOW);
    expect(seen).toEqual({ 41: 3, 44: 3 });
    expect(within(screen.getByTestId("doc-version")).getAllByRole("option")).toHaveLength(2);
  });

  it("keeps the version the reader chose through a failed read and its retry", async () => {
    replies = { 41: [ok(V1)], 44: [ok(V3), down(503), down(503), ok(V3)] };
    const { client } = await mount(locale, messages);
    await screen.findByTestId("doc-version");
    const select = screen.getByTestId("doc-version") as HTMLSelectElement;
    await waitFor(() => expect(select.options).toHaveLength(2));
    fireEvent.change(select, { target: { value: select.options[0].value } });
    expect(select.value).toBe(select.options[0].value);
    await refetch(client, 44);
    await screen.findByTestId("doc-history-partial", {}, SLOW);
    expect((screen.getByTestId("doc-version") as HTMLSelectElement).value).toBe(select.options[0].value);
    fireEvent.click(screen.getByTestId("doc-history-retry"));
    await waitFor(() => expect(screen.queryByTestId("doc-history-partial")).toBeNull(), SLOW);
    expect((screen.getByTestId("doc-version") as HTMLSelectElement).value).toBe(select.options[0].value);
  });

  it("keeps the comparison the reader set up when a refetch fails", async () => {
    replies = { 41: [ok(V1, V2)], 44: [ok(V3), down(503)] };
    const { client } = await mount(locale, messages);
    await screen.findByTestId("doc-diff");
    const base = screen.getByTestId("doc-base") as HTMLSelectElement;
    fireEvent.change(base, { target: { value: base.options[0].value } });
    await refetch(client, 44);
    await screen.findByTestId("doc-history-partial", {}, SLOW);
    expect(screen.getByTestId("doc-panel")).toHaveAttribute("data-mode", "lines");
    expect((screen.getByTestId("doc-base") as HTMLSelectElement).value).toBe(base.options[0].value);
    expect(screen.getByTestId("doc-diff")).toBeInTheDocument();
  });

  it.each([401, 403, 404])("shows nothing of a document once a %i follows a read", async (status) => {
    replies = { 41: [ok(V1)], 44: [ok(V3), down(status)] };
    const { client } = await mount(locale, messages);
    await waitFor(() => expect(screen.getByTestId("doc-version")).toBeInTheDocument());
    replies[41] = [down(status)];
    await refetch(client, 41);
    await refetch(client, 44);
    const body = await screen.findByTestId("doc-denied");
    expect(body).toHaveTextContent(doc.historyDenied);
    const panel = screen.getByTestId("doc-panel");
    expect(panel).not.toHaveAttribute("data-doc");
    expect(panel).not.toHaveTextContent("deploy.yaml");
    expect(screen.queryByTestId("doc-version")).toBeNull();
    expect(screen.queryByTestId("doc-text")).toBeNull();
    expect(screen.queryByTestId("doc-history-failed")).toBeNull();
    expect(screen.getByTestId("run-doc-sheet")).not.toHaveTextContent(/deploy\.yaml|Run/);
  });

  it("drops the versions of a source that is no longer permitted and keeps the others", async () => {
    replies = { 41: [ok(V1)], 44: [ok(V3), down(403)] };
    const { client } = await mount(locale, messages);
    await waitFor(() => expect(within(screen.getByTestId("doc-version")).getAllByRole("option")).toHaveLength(2));
    await refetch(client, 44);
    await waitFor(() => expect(within(screen.getByTestId("doc-version")).getAllByRole("option")).toHaveLength(1));
    expect(screen.queryByTestId("doc-history-partial")).toBeNull();
    expect(screen.getByTestId("doc-text")).toHaveTextContent("replicas: 2");
  });

  const reopen = async () => {
    fireEvent.click(screen.getByTestId("doc-close"));
    await waitFor(() => expect(screen.queryByTestId("doc-panel")).toBeNull());
    fireEvent.click(screen.getByText("open"));
    await screen.findByTestId("doc-panel");
  };

  const retryWhenIdle = async () => {
    const retry = await screen.findByTestId("doc-history-retry", {}, SLOW);
    await waitFor(() => expect(retry).not.toBeDisabled(), SLOW);
    fireEvent.click(retry);
  };

  it.each([401, 403, 404])("keeps a source's cached versions hidden through failed reads after a %i, reopened too, until a read succeeds", async (status) => {
    replies = { 41: [ok(V1)], 44: [ok(V3), down(status), down(status), down(503), down(503), down(503), down(503), ok(V3)] };
    const { client } = await mount(locale, messages);
    await waitFor(() => expect(within(screen.getByTestId("doc-version")).getAllByRole("option")).toHaveLength(2));
    await refetch(client, 44);
    await waitFor(() => expect(within(screen.getByTestId("doc-version")).getAllByRole("option")).toHaveLength(1));
    await refetch(client, 44);
    await screen.findByTestId("doc-history-partial", {}, SLOW);
    expect(within(screen.getByTestId("doc-version")).getAllByRole("option")).toHaveLength(1);
    expect(screen.getByTestId("doc-text")).toHaveTextContent("replicas: 2");
    expect(screen.getByTestId("doc-panel")).not.toHaveTextContent("replicas: 4");
    await reopen();
    await screen.findByTestId("doc-history-partial", {}, SLOW);
    expect(within(screen.getByTestId("doc-version")).getAllByRole("option")).toHaveLength(1);
    expect(await screen.findByTestId("doc-text")).toHaveTextContent("replicas: 2");
    expect(screen.getByTestId("doc-panel")).toHaveAttribute("data-doc", "deploy.yaml");
    expect(screen.getByTestId("doc-panel")).not.toHaveTextContent("replicas: 4");
    await retryWhenIdle();
    await waitFor(() => expect(within(screen.getByTestId("doc-version")).getAllByRole("option")).toHaveLength(2), SLOW);
    expect(screen.queryByTestId("doc-history-partial")).toBeNull();
  });

  it("names neither the document nor the run when one source is denied and the other fails, reopened too, and retries the failed one", async () => {
    replies = { 41: [ok(V1), down(403)], 44: [down(503), down(503), down(503), down(503), ok(V3)] };
    const { client } = await mount(locale, messages);
    await screen.findByTestId("doc-history-partial", {}, SLOW);
    await refetch(client, 41);
    const check = async () => {
      const notice = await screen.findByTestId("doc-history-failed", {}, SLOW);
      expect(notice).toHaveTextContent(doc.historyFailed);
      const panel = screen.getByTestId("doc-panel");
      expect(panel).not.toHaveAttribute("data-doc");
      expect(within(panel).getByRole("heading")).toHaveTextContent(doc.sheet);
      expect(panel).not.toHaveTextContent(/deploy\.yaml|replicas/);
      expect(screen.getByTestId("doc-body")).toHaveAttribute("aria-label", expect.not.stringContaining("deploy.yaml"));
      expect(screen.getByTestId("run-doc-sheet")).not.toHaveTextContent(/deploy\.yaml|Run/);
      expect(screen.queryByTestId("doc-version")).toBeNull();
    };
    await check();
    await reopen();
    await check();
    const before = seen[41];
    await retryWhenIdle();
    expect(await screen.findByTestId("doc-text", {}, SLOW)).toHaveTextContent("replicas: 4");
    expect(seen[41]).toBe(before);
    expect(within(screen.getByTestId("doc-version")).getAllByRole("option")).toHaveLength(1);
    expect(screen.getByTestId("doc-panel")).toHaveAttribute("data-doc", "deploy.yaml");
    expect(screen.getByTestId("doc-panel")).not.toHaveTextContent("replicas: 2");
    expect(screen.queryByTestId("doc-history-failed")).toBeNull();
  });

  it("drops a comparison whose earlier version came from a source that is denied, through later failed reads", async () => {
    const W = version(4, 44, 1, "replicas: 9\n");
    replies = { 41: [ok(V2)], 44: [ok(W), down(403), down(403), down(503)] };
    const { client } = await mount(locale, messages);
    await screen.findByTestId("doc-diff");
    await refetch(client, 44);
    await waitFor(() => expect(screen.queryByTestId("doc-diff")).toBeNull());
    await refetch(client, 44);
    await screen.findByTestId("doc-history-partial", {}, SLOW);
    expect(screen.queryByTestId("doc-diff")).toBeNull();
    expect(screen.getByTestId("doc-panel")).toHaveAttribute("data-mode", "read");
    expect(await screen.findByTestId("doc-text")).toHaveTextContent("replicas: 3");
    expect(screen.getByTestId("doc-panel")).not.toHaveTextContent("replicas: 9");
  });

  it("carries no failure or version over to another run", async () => {
    replies = { 41: [down(503)], 44: [down(503)], 51: [ok(V3)], 54: [EMPTY] };
    const { rerun } = await mount(locale, messages);
    await screen.findByTestId("doc-history-failed", {}, SLOW);
    rerun({ project: "demo", runIds: [51, 54] });
    expect(await screen.findByTestId("doc-text")).toHaveTextContent("replicas: 4");
    expect(screen.queryByTestId("doc-history-failed")).toBeNull();
    expect(screen.queryByTestId("doc-history-partial")).toBeNull();
    expect(seen[41]).toBe(2);
  });
});
