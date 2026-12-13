import { describe, expect, it } from "vitest";

import nextConfig from "../../next.config";

describe("old credential routes", () => {
  it("sends /accounts and /secrets to the matching Credentials tab", async () => {
    const redirects = (await nextConfig.redirects?.()) ?? [];
    const to = (source: string) => redirects.find((entry) => entry.source === source)?.destination;
    expect(to("/accounts")).toBe("/credentials");
    expect(to("/secrets")).toBe("/credentials?tab=secrets");
  });
});
