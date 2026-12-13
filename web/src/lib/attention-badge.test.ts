import { describe, expect, it } from "vitest";

import { ownFavicon, readShowCount, titleWithCount } from "./attention-badge";

describe("attention badge", () => {
  it("puts, changes and takes off the count before the title", () => {
    expect(titleWithCount("Inbox | Hub", 2)).toBe("(2) Inbox | Hub");
    expect(titleWithCount("(2) Inbox | Hub", 5)).toBe("(5) Inbox | Hub");
    expect(titleWithCount("(5) Inbox | Hub", 0)).toBe("Inbox | Hub");
    expect(titleWithCount("Inbox | Hub", 0)).toBe("Inbox | Hub");
  });

  it("shows the count until the member turns it off", () => {
    const store = (value: string | null) => ({ getItem: () => value });
    expect(readShowCount(store(null))).toBe(true);
    expect(readShowCount(store("on"))).toBe(true);
    expect(readShowCount(store("off"))).toBe(false);
  });

  it("draws the dot only on a favicon of the page's own origin", () => {
    const link = (href: string) => ({ href }) as HTMLLinkElement;
    expect(ownFavicon(link("https://hub.test/icon.svg"), "https://hub.test")).toBe(true);
    expect(ownFavicon(link("https://cdn.example/brand.png"), "https://hub.test")).toBe(false);
    expect(ownFavicon(null, "https://hub.test")).toBe(true);
  });
});
