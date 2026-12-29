// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { describe, expect, it } from "vitest";

import en from "../../../messages/en.json";
import vi_ from "../../../messages/vi.json";
import { JobFacts } from "./fires-sheet";
import { useCronCost } from "./hooks";
import type { CronJob } from "./queries";

const EXPECTED: Record<"en" | "vi", [number, string][]> = {
  en: [
    [0, "$0.00"],
    [0.0001, "$0.0001"],
    [0.0099, "$0.0099"],
    [0.0101, "$0.0101"],
    [0.015, "$0.015"],
    [0.0249, "$0.0249"],
    [31.3139, "$31.3139"],
  ],
  vi: [
    [0, "0,00 US$"],
    [0.0001, "0,0001 US$"],
    [0.0099, "0,0099 US$"],
    [0.0101, "0,0101 US$"],
    [0.015, "0,015 US$"],
    [0.0249, "0,0249 US$"],
    [31.3139, "31,3139 US$"],
  ],
};

function Cost({ value }: { value: number }) {
  const cost = useCronCost();
  return <span data-testid="cost">{cost(value)}</span>;
}

function wrap(locale: "en" | "vi", node: React.ReactNode) {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "en" ? en : vi_} timeZone="UTC">
      {node}
    </NextIntlClientProvider>,
  );
}

describe.each(["en", "vi"] as const)("cron cost in %s", (locale) => {
  it.each(EXPECTED[locale])("shows %s as %s", (value, text) => {
    wrap(locale, <Cost value={value} />);
    expect(screen.getByTestId("cost").textContent).toBe(text);
  });

  it("detail says direct runs, 24 hours, from queueing, no child runs", () => {
    const job = { kind: "command", command: "make", repo: "lumen-api", owner: "ana", paused: false, next_fire_at: null, cost_24h_usd: 31.3139, cron: "0 * * * *", timezone: "UTC" } as unknown as CronJob;
    wrap(locale, <JobFacts job={job} />);
    expect(screen.getByTestId("cron-sheet-cost").textContent).toBe(EXPECTED[locale][6][1]);
    const messages = locale === "en" ? en : vi_;
    expect(screen.getByText(messages.cron.fires.cost)).toBeInTheDocument();
    expect(screen.getByText(messages.cron.fires.costScope)).toBeInTheDocument();
  });
});

describe("unrecorded slot", () => {
  const base = { kind: "command", command: "make", repo: null, owner: "ana", paused: false, next_fire_at: null, cost_24h_usd: 0, cron: "0 * * * *", timezone: "UTC" };

  it("shows the first unrecorded minute", () => {
    const slot = { state: "unrecorded", slot: "2026-11-10T09:00:00Z", since: "2026-11-10T08:00:00Z", read_at: "2026-11-10T10:00:00Z", unknown_reason: null };
    wrap("en", <JobFacts job={{ ...base, unrecorded_slot: slot } as unknown as CronJob} />);
    expect(screen.getByTestId("cron-sheet-unrecorded")).toBeInTheDocument();
    expect(screen.getByText(en.cron.fires.unrecordedScope)).toBeInTheDocument();
  });

  it.each([null, undefined, { state: "none", slot: null, since: null, read_at: "2026-11-10T10:00:00Z", unknown_reason: null }])("shows nothing for %s", (slot) => {
    wrap("en", <JobFacts job={{ ...base, unrecorded_slot: slot } as unknown as CronJob} />);
    expect(screen.queryByTestId("cron-sheet-unrecorded")).toBeNull();
  });
});

describe.each(["en", "vi"] as const)("inbound webhook in %s", (locale) => {
  const messages = (locale === "en" ? en : vi_).cron.fires;
  const base = { kind: "agent", agent: "lumen-pm", owner: "ana", paused: false, next_fire_at: null, cost_24h_usd: 0, cron: "0 * * * *", timezone: "UTC" };

  it.each([
    [{ hook: true }, messages.hookOn],
    [{ hook: false }, messages.hookOff],
    [{}, messages.hookUnknown],
    [{ hook: true, paused: true, paused_reason: "holiday" }, messages.hookOn],
  ])("agent job %j reads %s", (extra, text) => {
    wrap(locale, <JobFacts job={{ ...base, ...extra } as unknown as CronJob} />);
    expect(screen.getByTestId("cron-sheet-hook").textContent).toContain(text);
    expect(screen.getByText(messages.hook)).toBeInTheDocument();
    if ("paused" in extra) expect(screen.getByText("holiday")).toBeInTheDocument();
  });

  it.each(["command", "plan"])("%s job shows no webhook fact", (kind) => {
    wrap(locale, <JobFacts job={{ ...base, kind, hook: true } as unknown as CronJob} />);
    expect(screen.queryByTestId("cron-sheet-hook")).toBeNull();
  });
});

describe("cron cost wording", () => {
  it("column and detail name the scope in both languages", () => {
    expect(en.cron.list.columns.cost).toMatch(/direct run/i);
    expect(en.cron.fires.costScope).toMatch(/queued/);
    expect(en.cron.fires.costScope).toMatch(/Child runs are not included/);
    expect(vi_.cron.list.columns.cost).toMatch(/run trực tiếp/);
    expect(vi_.cron.fires.costScope).toMatch(/xếp hàng/);
    expect(vi_.cron.fires.costScope).toMatch(/run con/);
  });
});
