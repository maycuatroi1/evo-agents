// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import messages from "../../../messages/en.json";

import { type CapacityPool, lowPools } from "./capacity-model";
import { CapacityChip } from "./capacity-chip";

const NOW = Date.parse("2026-11-30T12:00:00Z");
const IN = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString();

function pool(id: string, provider: string, session: number, weekly: number, extra: Partial<CapacityPool> = {}): CapacityPool {
  return {
    id,
    provider,
    accounts: 2,
    ready: 2,
    cooling: 0,
    session: { percent: session, resets_at: IN(72) },
    weekly: { percent: weekly, resets_at: IN(3 * 24 * 60) },
    reported_at: new Date(NOW - 60_000).toISOString(),
    ...extra,
  };
}

const { call } = vi.hoisted(() => ({ call: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ call }));
vi.mock("@/lib/api/browser", () => ({ browserApi: () => ({ GET: vi.fn() }) }));

function show(pools: CapacityPool[]) {
  call.mockResolvedValue({ pools });
  vi.setSystemTime(NOW);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" messages={messages}>
        <CapacityChip />
      </NextIntlClientProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("capacity chip", () => {
  it("does not render while every pool is under 80% in every window and has an account to take", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    show([pool("env:A", "claude", 79, 60), pool("gateway:zai", "zai", 10, 5)]);
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.queryByTestId("capacity-chip")).toBeNull();
  });

  it("names the most urgent provider, folds the others into +N and keeps the whole label for a screen reader", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    show([pool("env:A", "claude", 92, 40), pool("gateway:zai", "zai", 81, 10), pool("env:B", "openai", 85, 10)]);
    const chip = await screen.findByTestId("capacity-chip");
    expect(chip).toHaveTextContent("Claude 92%");
    expect(chip).toHaveTextContent("resets in 1 h 12 min");
    expect(chip).toHaveTextContent("+2");
    expect(chip.getAttribute("aria-label")).toBe("Claude capacity: 92% used. Resets in 1 h 12 min. 2 more pools are low");
    expect(screen.getByTestId("capacity-chip-dot")).toBeInTheDocument();
  });

  it("shows when no account of a pool can be taken, though no window is at 80%", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    show([pool("env:A", "claude", 10, 10, { ready: 0, cooling: 2 })]);
    const chip = await screen.findByTestId("capacity-chip");
    expect(chip).toHaveTextContent("Claude cooling down");
  });
});

describe("capacity pools", () => {
  it("lists the low pools with the exhausted ones first, then by the share used", () => {
    const found = lowPools([pool("a", "claude", 85, 0), pool("b", "zai", 99, 0), pool("c", "openai", 10, 10, { ready: 0, cooling: 1 }), pool("d", "x", 50, 50)]);
    expect(found.map((one) => one.id)).toEqual(["c", "b", "a"]);
  });
});
