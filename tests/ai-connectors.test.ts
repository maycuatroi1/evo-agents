import { describe, expect, it, vi } from "vitest";
import { CONNECTORS, connector, keyEnv } from "@/lib/ai/connectors";

describe("AI connectors", () => {
  it("cover language, design, video and voice tools", () => {
    const by = (cap: string) => CONNECTORS.filter((c) => c.capability === cap).map((c) => c.id);
    expect(by("text")).toEqual(["chatgpt", "claude", "perplexity"]);
    expect(by("image")).toEqual(["midjourney", "firefly"]);
    expect(by("video")).toEqual(["kling", "runway"]);
    expect(by("voice")).toEqual(["elevenlabs"]);
    expect(connector("nope", {})).toBeNull();
  });

  it("run in sandbox mode without a gateway and a key, and call nothing", async () => {
    const fetchSpy = vi.fn();
    for (const env of [{}, { AI_GATEWAY_URL: "https://gw.lumenops.example" }, { [keyEnv("claude")]: "k" }]) {
      const c = connector("claude", env, fetchSpy as unknown as typeof fetch)!;
      expect(c.mode).toBe("sandbox");
      expect((await c.generate("Spring launch")).mode).toBe("sandbox");
    }
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("give the same sandbox output for the same prompt, and another for another", async () => {
    const c = connector("midjourney", {})!;
    const a = await c.generate("A calm morning banking scene");
    const b = await c.generate("A calm morning banking scene");
    const other = await c.generate("A busy evening street");
    expect(a).toEqual(b);
    expect(other.url).not.toEqual(a.url);
    expect(a.url).toMatch(/^sandbox:\/\/midjourney\/[0-9a-f]{12}\.png$/);
    expect((await connector("chatgpt", {})!.generate("x")).url).toBeNull();
    expect((await connector("elevenlabs", {})!.generate("x")).url).toMatch(/\.mp3$/);
  });

  it("go live through the adapter gateway with the connector's key", async () => {
    const fetchSpy = vi.fn(async () => Response.json({ text: "done", url: "https://cdn.lumenops.example/a.png" }));
    const env = { AI_GATEWAY_URL: "https://gw.lumenops.example/", [keyEnv("firefly")]: "fk" };
    const c = connector("firefly", env, fetchSpy as unknown as typeof fetch)!;
    expect(c.mode).toBe("live");
    const out = await c.generate("prompt");
    expect(out).toMatchObject({ mode: "live", text: "done", url: "https://cdn.lumenops.example/a.png" });
    const [url, init] = fetchSpy.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("https://gw.lumenops.example/v1/generate");
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer fk");
    expect(JSON.parse(init.body as string)).toEqual({ provider: "firefly", capability: "image", prompt: "prompt" });
  });

  it("drop a live URL that is not https, and raise a refusal", async () => {
    const env = { AI_GATEWAY_URL: "https://gw", [keyEnv("runway")]: "k" };
    const odd = vi.fn(async () => Response.json({ text: "t", url: "javascript:alert(1)" }));
    expect((await connector("runway", env, odd as unknown as typeof fetch)!.generate("p")).url).toBeNull();
    const refused = vi.fn(async () => new Response("", { status: 429 }));
    await expect(connector("runway", env, refused as unknown as typeof fetch)!.generate("p")).rejects.toThrow(/429/);
  });
});
