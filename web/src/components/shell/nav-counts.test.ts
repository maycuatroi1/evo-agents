import { describe, expect, it } from "vitest";

import type { components } from "@/lib/api/schema";

import { badgeOf, needsYouOf } from "./nav-counts";

type NotificationCount = components["schemas"]["NotificationCount"];

const count = (extra: Partial<NotificationCount> = {}): NotificationCount => ({
  unread: 0,
  open_decisions: 0,
  open_proposals: 0,
  open_items: 0,
  needs_you: 0,
  needs_you_unread: 0,
  waits: 0,
  ...extra,
});

describe("what needs you", () => {
  it("is the hub's needs_you, the decisions and proposals that ask the member", () => {
    expect(needsYouOf(count({ open_decisions: 2, open_proposals: 1, needs_you: 3 }))).toBe(3);
  });

  it("leaves out the unread notices and the waits on other work", () => {
    expect(needsYouOf(count({ unread: 9, waits: 4, needs_you: 1, open_decisions: 1 }))).toBe(1);
    expect(needsYouOf(count({ unread: 5, waits: 2 }))).toBe(0);
  });

  it("is unknown until the count is read", () => {
    expect(needsYouOf(undefined)).toBeNull();
    expect(badgeOf(undefined)).toBeNull();
  });

  it("badges only what waits unread, so marking read clears the badge", () => {
    expect(badgeOf(count({ needs_you: 128, needs_you_unread: 0 }))).toBe(0);
    expect(badgeOf(count({ needs_you: 128, needs_you_unread: 2, unread: 7 }))).toBe(2);
  });
});
