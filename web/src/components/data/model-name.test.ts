import { describe, expect, it } from "vitest";

import { modelName, modelOf } from "./model-name";

const spent = (model: string, total: number) => ({ model, tokens: { total } });

describe("modelName", () => {
  it.each([
    ["claude-opus-5-5", "Opus 5.5"],
    ["claude-haiku-4-5-20251001", "Haiku 4.5"],
    ["claude-opus-4-20250514", "Opus 4"],
    ["claude-3-5-sonnet-20241022", "Sonnet 3.5"],
    ["claude-opus-5-5[1m]", "Opus 5.5 1M"],
    ["gpt-5.6-codex", "gpt-5.6-codex"],
    ["opus", "opus"],
  ])("reads %s as %s", (id, name) => expect(modelName(id)).toBe(name));
});

describe("modelOf", () => {
  it("finds the version behind an alias in what the run spent", () => {
    const spend = { models: [spent("claude-haiku-5-5", 9000), spent("claude-opus-5-5", 5000)] };
    expect(modelOf({ model_used: "opus", spend })).toBe("claude-opus-5-5");
    expect(modelOf({ model_used: "opus[1m]", spend })).toBe("claude-opus-5-5");
  });

  it("takes the model that spent most when the run names none", () => {
    expect(modelOf({ spend: { models: [spent("claude-haiku-5-5", 40), spent("claude-opus-5-6", 7000)] } })).toBe("claude-opus-5-6");
  });

  it("keeps what the worker reported over what was asked, and says nothing when nothing is known", () => {
    expect(modelOf({ model: "sonnet", model_used: "claude-opus-5-5" })).toBe("claude-opus-5-5");
    expect(modelOf({ model: "opus" })).toBe("opus");
    expect(modelOf({ spend: null })).toBeNull();
  });
});
