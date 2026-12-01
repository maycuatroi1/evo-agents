import { afterEach, describe, expect, it, vi } from "vitest";

import type { ApiClient } from "@/lib/api/client";

import { MAX_ROUTE_FILE_BYTES } from "./bridge";
import { hubReader } from "./bridge-hub";

vi.mock("@/lib/api/csrf", () => ({ csrfHeaders: async () => ({ "X-Evo-CSRF": "token" }) }));

const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
const JSON_TYPE = { "content-type": "application/json" };

type Sent = { url: string; init: RequestInit };

/** The hub's origin for the reader, and a fetch that records each call and answers with `answer`. */
function hub(answer: (sent: Sent) => Response): Sent[] {
  const sent: Sent[] = [];
  vi.stubGlobal("window", { location: { origin: "https://hub.test" } });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: URL, init: RequestInit) => {
      const call = { url: String(url), init };
      sent.push(call);
      return answer(call);
    }),
  );
  return sent;
}

describe("a route of the plugin through the bridge", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("sends a Blob as it is, with its own type, and answers an image with a Blob", async () => {
    const sent = hub(({ init }) =>
      init.method === "POST"
        ? new Response(JSON.stringify({ name: "receipt.png" }), { status: 201, headers: JSON_TYPE })
        : new Response(new Blob([PNG], { type: "image/png" }), { headers: { "content-type": "image/png" } }),
    );
    const reader = hubReader({} as ApiClient, "demo", "northwind-ledger");
    const file = new Blob([PNG], { type: "image/png" });
    const kept = await reader.route({ method: "POST", path: "receipts", query: {}, body: file });
    expect(kept).toEqual({ status: 201, body: { name: "receipt.png" } });
    expect(sent[0].url).toBe("https://hub.test/v1/x/northwind-ledger/demo/receipts");
    expect(sent[0].init.body).toBe(file);
    expect(sent[0].init.headers).toMatchObject({ "content-type": "image/png", "X-Evo-CSRF": "token" });

    const shown = await reader.route({ method: "GET", path: "receipts/receipt.png", query: {} });
    expect(shown.status).toBe(200);
    expect(shown.body).toBeInstanceOf(Blob);
    expect(new Uint8Array(await (shown.body as Blob).arrayBuffer())).toEqual(PNG);
  });

  it("refuses an image larger than a file the bridge carries", async () => {
    const declared = { "content-type": "image/png", "content-length": String(MAX_ROUTE_FILE_BYTES + 1) };
    hub(() => new Response("", { headers: declared }));
    const reader = hubReader({} as ApiClient, "demo", "northwind-ledger");
    await expect(reader.route({ method: "GET", path: "receipts/big.png", query: {} })).rejects.toMatchObject({
      code: "too_large",
    });
  });
});
