import { describe, expect, it, vi } from "vitest";
import { CONNECTORS, connector } from "@/lib/ai/connectors";
import { ADAPTER_CONNECTOR_IDS } from "@/lib/connectors/registry";

// The earlier connector interface, now a sandbox view of the registry's media connectors.
describe("AI connectors (the earlier interface)", () => {
  it("list the registry's media connectors, no text connector and no Midjourney", () => {
    expect(CONNECTORS.map((c) => c.id)).toEqual(ADAPTER_CONNECTOR_IDS);
    const by = (cap: string) => CONNECTORS.filter((c) => c.capability === cap).map((c) => c.id);
    expect(by("text")).toEqual([]);
    expect(by("image")).toEqual(expect.arrayContaining(["firefly", "gptimage", "imagen", "flux"]));
    expect(by("video")).toEqual(expect.arrayContaining(["veo", "runway", "kling", "luma"]));
    expect(by("voice")).toEqual(expect.arrayContaining(["elevenlabs", "fptai", "viettel"]));
    expect(CONNECTORS.some((c) => /midjourney/i.test(`${c.id} ${c.label}`))).toBe(false);
    expect(connector("nope", {})).toBeNull();
    expect(connector("chatgpt", {})).toBeNull();
  });

  it("run in sandbox mode whatever the environment holds, and call nothing", async () => {
    const fetchSpy = vi.fn();
    for (const env of [{}, { AI_GATEWAY_URL: "https://gw.lumenops.example", AI_KEY_RUNWAY: "fake-key" }]) {
      const c = connector("runway", env, fetchSpy as unknown as typeof fetch)!;
      expect(c.mode).toBe("sandbox");
      expect((await c.generate("Spring launch")).mode).toBe("sandbox");
    }
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("give the same sandbox output for the same prompt, and another for another", async () => {
    const c = connector("firefly")!;
    const a = await c.generate("A calm morning banking scene");
    const b = await c.generate("A calm morning banking scene");
    const other = await c.generate("A busy evening street");
    expect(a).toEqual(b);
    expect(other.url).not.toEqual(a.url);
    expect(a).toMatchObject({ connector: "firefly", capability: "image", mode: "sandbox" });
    expect(a.url).toMatch(/^sandbox:\/\/firefly\/[0-9a-f]{12}\.png$/);
    expect((await connector("kling")!.generate("x")).url).toMatch(/\.mp4$/);
    expect((await connector("elevenlabs")!.generate("x")).url).toMatch(/\.mp3$/);
  });
});
