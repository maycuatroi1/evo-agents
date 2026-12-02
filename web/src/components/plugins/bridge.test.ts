import { describe, expect, it, vi } from "vitest";

import { MAX_LINK_CHARS } from "@/lib/https-link";

import {
  allowedMethods,
  answer,
  BRIDGE,
  type BridgeContext,
  BridgeError,
  type BridgeRequest,
  FRAME_HEIGHT,
  type Host,
  KIT,
  MAX_PARAMS_BYTES,
  MAX_ROUTE_FILE_BYTES,
  MAX_TOAST_CHARS,
  navigateTarget,
  readRequest,
  reply,
} from "./bridge";

const CONTEXT: BridgeContext = {
  bridge: BRIDGE,
  project: "demo",
  plugin: "sample",
  page: "board",
  viewer: { login: "octo", role: "reader" },
  locale: "en",
  theme: "light",
  methods: [],
  location: { path: "items/12", query: { tab: "open" } },
  kit: KIT,
};

type TestHost = Host & { calls: string[]; grant: string[]; reads: number };

/** A host whose hub records each call, granting the plugin `grant`, which a test changes as a project would. */
function host(): TestHost {
  const calls: string[] = [];
  const record =
    (name: string, result: unknown = { ok: name }) =>
    async (...args: unknown[]) => {
      calls.push(`${name} ${JSON.stringify(args)}`);
      return result;
    };
  const page: TestHost = {
    calls,
    grant: [],
    reads: 0,
    context: () => CONTEXT,
    resize: vi.fn(),
    navigate: vi.fn(),
    toast: vi.fn(),
    openLink: vi.fn(),
    granted: async () => {
      page.reads += 1;
      return page.grant;
    },
    hub: {
      runs: record("runs", { runs: [], total: 0 }),
      run: record("run"),
      plans: record("plans", []),
      plan: record("plan"),
      memories: record("memories"),
      route: record("route", { status: 200, body: { hello: "world" } }) as Host["hub"]["route"],
      records: record("records", { records: [], next_after: null }),
    },
  };
  return page;
}

/** `request` answered for a page whose plugin the project grants `grant` now. */
function ask(page: TestHost, request: BridgeRequest, grant: string[]): Promise<unknown> {
  page.grant = grant;
  return answer(request, page);
}

const request = (method: string, params: Record<string, unknown> = {}): BridgeRequest => ({ id: 1, method, params });

async function refusal(promise: Promise<unknown>): Promise<BridgeError> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof BridgeError) return error;
    throw error;
  }
  throw new Error("the call was not refused");
}

describe("bridge evo-plugin/1", () => {
  it("opens a method only when the project granted the permission it needs", () => {
    expect(allowedMethods([])).toEqual(["context", "resize", "route", "navigate", "toast", "openLink"]);
    expect(allowedMethods(["runs:read", "chats:write"])).toEqual([
      ...["context", "resize", "route", "navigate", "toast", "openLink"],
      ...["runs.list", "runs.get"],
    ]);
    expect(allowedMethods(["plans:read", "memories:read"])).toContain("memories.list");
  });

  it("reads a request, ignores what is not the bridge's, and refuses what it cannot answer", () => {
    expect(readRequest("hello")).toBeNull();
    expect(readRequest({ type: "webpackOk" })).toBeNull();
    expect(readRequest({ bridge: BRIDGE, id: "a", method: "context" })).toEqual({ id: "a", method: "context", params: {} });
    const older = readRequest({ bridge: "evo-plugin/0", id: 3, method: "context" });
    expect(older).toMatchObject({ id: 3, error: { code: "unsupported_bridge" } });
    expect(readRequest({ bridge: BRIDGE, method: "context" })).toMatchObject({ id: null, error: { code: "invalid_request" } });
    expect(readRequest({ bridge: BRIDGE, id: 1, method: "x", params: [1] })).toMatchObject({ error: { code: "invalid_params" } });
    const big = { bridge: BRIDGE, id: 1, method: "route", params: { body: "x".repeat(MAX_PARAMS_BYTES) } };
    expect(readRequest(big)).toMatchObject({ error: { code: "too_large" } });
  });

  it("refuses a method the project did not grant before it reaches the hub", async () => {
    const page = host();
    const error = await refusal(ask(page, request("plans.list"), ["runs:read"]));
    expect(error.code).toBe("not_granted");
    expect(error.message).toBe("plans.list needs plans:read, which project demo did not grant this plugin");
    expect((await refusal(ask(page, request("secrets.list"), ["runs:read"]))).code).toBe("unknown_method");
    expect((await refusal(ask(page, request("toString"), []))).code).toBe("unknown_method");
    expect(page.calls).toEqual([]);
  });

  it("reads the grant again before each method that needs one, so a grant taken back closes it at once", async () => {
    const page = host();
    expect(await ask(page, request("runs.list"), ["runs:read"])).toEqual({ runs: [], total: 0 });
    expect(page.reads).toBe(1);
    // the project disabled the plugin, or an upgrade asked for less, while the page stayed open
    const error = await refusal(ask(page, request("runs.get", { id: 3 }), []));
    expect(error.code).toBe("not_granted");
    expect(page.reads).toBe(2);
    expect(page.calls).toEqual(['runs [{"limit":20,"offset":0}]']); // the refused call never reached the hub
    // what every page has asks for no grant
    await ask(page, request("context"), []);
    await ask(page, request("resize", { height: 300 }), []);
    await ask(page, request("route", { path: "hello" }), []);
    expect(page.reads).toBe(2);
  });

  it("answers a granted method through the hub with its checked params", async () => {
    const page = host();
    expect(await ask(page, request("context"), [])).toBe(CONTEXT);
    expect(await ask(page, request("runs.list", { state: ["running"], limit: 5 }), ["runs:read"])).toEqual({ runs: [], total: 0 });
    await ask(page, request("runs.get", { id: 12 }), ["runs:read"]);
    await ask(page, request("plans.get", { id: "hub-agent-plugins" }), ["plans:read"]);
    expect(page.calls).toEqual([
      'runs [{"state":["running"],"limit":5,"offset":0}]',
      "run [12]",
      'plan ["hub-agent-plugins"]',
    ]);
    const bad = [
      request("runs.list", { limit: 500 }),
      request("runs.list", { state: ["exploded"] }),
      request("runs.get", {}),
      request("plans.get", { id: "../etc" }),
    ];
    for (const each of bad) expect((await refusal(ask(page, each, ["runs:read", "plans:read"]))).code).toBe("invalid_params");
  });

  it("calls only the plugin's own routes, by a relative path", async () => {
    const page = host();
    const answered = await ask(page, request("route", { method: "POST", path: "items/12", body: { a: 1 } }), []);
    expect(answered).toEqual({ status: 200, body: { hello: "world" } });
    expect(page.calls).toEqual(['route [{"method":"POST","path":"items/12","query":{},"body":{"a":1}}]']);
    for (const path of ["/v1/plugins", "../../admin", "a/../b", "https://evil.test/x", "a b"]) {
      expect((await refusal(ask(page, request("route", { path }), []))).code).toBe("invalid_params");
    }
    expect((await refusal(ask(page, request("route", { path: "a", body: {} }), []))).code).toBe("invalid_params");
    expect((await refusal(ask(page, request("route", { path: "a", method: "TRACE" }), []))).code).toBe("invalid_params");
  });

  it("carries a file to the plugin's route as a Blob, which no bound of JSON counts", async () => {
    const page = host();
    const bodies: unknown[] = [];
    page.hub.route = async (call) => {
      bodies.push(call.body);
      return { status: 201, body: { name: "receipt.png" } };
    };
    const file = new Blob([new Uint8Array(5 * 1024 * 1024)], { type: "image/png" }); // a 5 MB screenshot
    const params = { method: "POST", path: "receipts", body: file };
    const read = readRequest({ bridge: BRIDGE, id: 1, method: "route", params });
    expect(read).toEqual({ id: 1, method: "route", params });
    expect(await ask(page, read as BridgeRequest, [])).toEqual({ status: 201, body: { name: "receipt.png" } });
    expect(bodies).toHaveLength(1);
    expect(bodies[0]).toBe(file);
    const huge = new Blob([new Uint8Array(MAX_ROUTE_FILE_BYTES + 1)], { type: "image/png" });
    const over = await refusal(ask(page, request("route", { method: "POST", path: "receipts", body: huge }), []));
    expect(over.code).toBe("too_large");
    expect((await refusal(ask(page, request("route", { path: "receipts", body: file }), []))).code).toBe("invalid_params");
    expect(bodies).toHaveLength(1);
  });

  it("sizes the frame within its bounds", async () => {
    const page = host();
    expect(await ask(page, request("resize", { height: 99_999 }), [])).toEqual({ height: FRAME_HEIGHT.max });
    expect(page.resize).toHaveBeenCalledWith(FRAME_HEIGHT.max);
    expect(await ask(page, request("resize", { height: 10 }), [])).toEqual({ height: FRAME_HEIGHT.min });
    expect((await refusal(ask(page, request("resize", { height: "tall" }), []))).code).toBe("invalid_params");
  });

  it("passes a height of 0 or less on as 0, a page that shows nothing", async () => {
    const page = host();
    expect(await ask(page, request("resize", { height: 0 }), [])).toEqual({ height: 0 });
    expect(page.resize).toHaveBeenCalledWith(0);
    expect(await ask(page, request("resize", { height: -5 }), [])).toEqual({ height: 0 });
  });

  it("replies with the result or the error, and never with what a failure held", () => {
    expect(reply(7, { result: undefined })).toEqual({ bridge: BRIDGE, id: 7, result: null });
    const refused = new BridgeError("hub_refused", "no access", 403);
    expect(reply(7, { error: refused })).toEqual({
      bridge: BRIDGE,
      id: 7,
      error: { code: "hub_refused", message: "no access", status: 403 },
    });
    expect(reply("x", { error: new Error("token evh_secret leaked") })).toEqual({
      bridge: BRIDGE,
      id: "x",
      error: { code: "hub_unavailable", message: "the hub did not answer" },
    });
  });

  it("gives the page its location and the kit's version in the context", async () => {
    const context = (await ask(host(), request("context"), [])) as BridgeContext;
    expect(context.location).toEqual({ path: "items/12", query: { tab: "open" } });
    expect(context.kit).toBe(1);
  });

  it("navigates the hub's page to a page of this project or another one, without asking for a grant", async () => {
    const page = host();
    expect(await ask(page, request("navigate", { to: "/p/demo/x/sample/board/items/3?tab=done" }), [])).toEqual({
      to: "/p/demo/x/sample/board/items/3?tab=done",
    });
    expect(await ask(page, request("navigate", { to: "/p/demo/runs/12#log" }), [])).toEqual({ to: "/p/demo/runs/12#log" });
    expect(await ask(page, request("navigate", { to: "/p/northwind/x/sample/board?tab=open" }), [])).toEqual({
      to: "/p/northwind/x/sample/board?tab=open",
    });
    expect(page.navigate).toHaveBeenNthCalledWith(1, "/p/demo/x/sample/board/items/3?tab=done");
    expect(page.navigate).toHaveBeenNthCalledWith(2, "/p/demo/runs/12#log");
    expect(page.navigate).toHaveBeenNthCalledWith(3, "/p/northwind/x/sample/board?tab=open");
    expect(page.reads).toBe(0);
    const refused = [
      "/p/demo", // not under the project's pages
      "/p/northwind",
      "/p/", // no project
      "/p//runs",
      "/p/Northwind/runs", // not a project's name
      "/p/-demo/runs",
      "/p/de%6do/runs",
      "/p/demo/%2e%2e/lumen", // leaves the project's pages once normalised
      "/p/demo/../../admin",
      "/p/%2e%2e/admin",
      "/admin",
      "/x/sample/board",
      "https://evil.test/p/demo/runs",
      "//evil.test/p/demo/runs",
      "javascript:alert(1)//p/demo/runs",
      "/p/demo/\\evil.test",
      "/p/demo//runs",
      "runs",
      "/p/demo/x" + "a".repeat(3000),
      42,
      undefined,
    ];
    for (const to of refused) {
      const error = await refusal(ask(page, request("navigate", { to }), []));
      expect(error.code).toBe("invalid_params");
      expect(error.message).toBe("to is a path of a project's pages, such as /p/demo/runs");
    }
    expect(page.navigate).toHaveBeenCalledTimes(3);
    expect(navigateTarget("/p/demo/a/./b/../c", "demo")).toBe("/p/demo/a/c");
    expect(navigateTarget("/p/demo/../lumen/runs", "demo")).toBe("/p/lumen/runs");
  });

  it("shows a toast of a known tone with a bounded text", async () => {
    const page = host();
    expect(await ask(page, request("toast", { text: "Saved northwind", tone: "success" }), [])).toEqual({ shown: true });
    await ask(page, request("toast", { text: "  Note  " }), []);
    expect(page.toast).toHaveBeenNthCalledWith(1, "Saved northwind", "success");
    expect(page.toast).toHaveBeenNthCalledWith(2, "Note", "info");
    await ask(page, request("toast", { text: "x".repeat(MAX_TOAST_CHARS), tone: "error" }), []);
    const bad = [
      { text: "x".repeat(MAX_TOAST_CHARS + 1) },
      { text: "" },
      { text: "   " },
      { text: 12 },
      { text: "Hi", tone: "running" },
      { text: "Hi", tone: "warning" },
    ];
    for (const params of bad) expect((await refusal(ask(page, request("toast", params), []))).code).toBe("invalid_params");
    expect(page.toast).toHaveBeenCalledTimes(3);
    expect(page.reads).toBe(0);
  });

  it("opens an https link in a new tab without asking for a grant, and refuses any other URL", async () => {
    const page = host();
    expect(await ask(page, request("openLink", { url: "https://lumenops.example/docs?q=1#a" }), [])).toEqual({ opened: true });
    await ask(page, request("openLink", { url: "https://NORTHWIND.example" }), []);
    expect(page.openLink).toHaveBeenNthCalledWith(1, "https://lumenops.example/docs?q=1#a");
    expect(page.openLink).toHaveBeenNthCalledWith(2, "https://northwind.example/");
    await ask(page, request("openLink", { url: "https://lumenops.example/" + "a".repeat(MAX_LINK_CHARS - 25) }), []);
    const refused = [
      "http://lumenops.example/",
      "javascript:alert(1)",
      "data:text/html,hi",
      "/p/demo/runs",
      "//lumenops.example/docs",
      "lumenops.example",
      "https://user:secret@lumenops.example/",
      "https://lumenops.example/a b",
      "https://lumenops.example/" + "a".repeat(MAX_LINK_CHARS - 24),
      42,
      undefined,
    ];
    for (const url of refused) {
      const error = await refusal(ask(page, request("openLink", { url }), []));
      expect(error.code).toBe("invalid_params");
    }
    expect(page.openLink).toHaveBeenCalledTimes(3);
    expect(page.reads).toBe(0);
  });

  it("opens the records methods with records:use and checks their names before the hub", async () => {
    expect(allowedMethods(["records:use"])).toEqual([
      ...["context", "resize", "route", "navigate", "toast", "openLink"],
      ...["records.list", "records.get", "records.put", "records.delete"],
    ]);
    const page = host();
    expect((await refusal(ask(page, request("records.list", { collection: "notes" }), ["runs:read"]))).code).toBe("not_granted");
    await ask(page, request("records.list", { collection: "notes", after: "a", limit: 10 }), ["records:use"]);
    await ask(page, request("records.get", { collection: "notes", key: "a.b" }), ["records:use"]);
    await ask(page, request("records.put", { collection: "notes", key: "a", body: { x: 1 }, audience: "writer", revision: 2 }), ["records:use"]);
    await ask(page, request("records.delete", { collection: "notes", key: "a", revision: 3 }), ["records:use"]);
    expect(page.calls).toEqual([
      'records [{"op":"list","collection":"notes","after":"a","limit":10}]',
      'records [{"op":"get","collection":"notes","key":"a.b"}]',
      'records [{"op":"put","collection":"notes","key":"a","body":{"x":1},"audience":"writer","revision":2}]',
      'records [{"op":"delete","collection":"notes","key":"a","revision":3}]',
    ]);
    const bad: [string, Record<string, unknown>][] = [
      ["records.list", { collection: "Notes" }],
      ["records.list", { collection: "notes", limit: 500 }],
      ["records.get", { collection: "notes", key: "../x" }],
      ["records.put", { collection: "notes", key: "a", body: [1] }],
      ["records.put", { collection: "notes", key: "a", body: {}, audience: "nobody" }],
      ["records.delete", { collection: "notes", key: "a", revision: -1 }],
    ];
    for (const [method, params] of bad) {
      expect((await refusal(ask(page, request(method, params), ["records:use"]))).code).toBe("invalid_params");
    }
    expect(page.calls).toHaveLength(4);
  });
});
