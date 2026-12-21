import { describe, expect, it } from "vitest";

import { domainsEdit } from "./model";

describe("domainsEdit", () => {
  it("splits the text into hosts to add and hosts to remove", () => {
    expect(domainsEdit(["github.com", "gist.github.com"], "GitHub.com, example.org")).toEqual({
      add: ["example.org"],
      remove: ["gist.github.com"],
      invalid: [],
    });
  });

  it("names the hosts that are not host names", () => {
    expect(domainsEdit(["github.com"], "github.com https://x.io -bad.com").invalid).toEqual(["https://x.io", "-bad.com"]);
  });

  it("finds no change when the text names the same hosts", () => {
    expect(domainsEdit(["a.com", "b.com"], "b.com a.com")).toEqual({ add: [], remove: [], invalid: [] });
  });
});
