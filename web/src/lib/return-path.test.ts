import { describe, expect, it } from "vitest";

import { loginHref, returnPath } from "./return-path";

describe("returnPath", () => {
  it("keeps a path of this hub and drops anything else", () => {
    expect(returnPath("/oauth/consent?request=a.b")).toBe("/oauth/consent?request=a.b");
    for (const bad of ["//evil.test", "/\\evil", "https://evil.test/x", "x", "", undefined, ["/a"]]) {
      expect(returnPath(bad), String(bad)).toBeNull();
    }
  });

  it("puts the path in the login link", () => {
    expect(loginHref(null)).toBe("/login");
    expect(loginHref("/oauth/consent?request=a")).toBe("/login?next=%2Foauth%2Fconsent%3Frequest%3Da");
  });
});
