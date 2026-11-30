// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import messages from "../../../messages/en.json";

import { AccountUsageNote } from "./account-usage-note";

const NOW = Date.parse("2026-11-30T12:00:00Z");

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function show(last_usage: Parameters<typeof AccountUsageNote>[0]["account"]["last_usage"]) {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  return render(
    <NextIntlClientProvider locale="en" messages={messages}>
      <AccountUsageNote account={{ last_usage }} />
    </NextIntlClientProvider>,
  );
}

describe("the usage note of the account field", () => {
  it("says the share used and when the nearest window resets", async () => {
    show({ status: "allowed", windows: { five_hour: { utilization: 0.42, resets_at: new Date(NOW + 168 * 60_000).toISOString() } } });
    expect(await screen.findByTestId("dispatch-account-usage")).toHaveTextContent("42% used, resets in 2 h 48 min");
  });

  it("says nothing before a report", () => {
    show(null);
    expect(screen.queryByTestId("dispatch-account-usage")).toBeNull();
  });
});
