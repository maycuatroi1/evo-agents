// @vitest-environment jsdom
import { render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";

import en from "../../../messages/en.json";
import vi_ from "../../../messages/vi.json";
import { FiresTable } from "./fires-sheet";
import type { CronFire, CronJob } from "./queries";

const SAME_TIME = "2026-12-19T01:00:00Z";

function fire(id: number, outcome: CronFire["outcome"], run_id: number | null): CronFire {
  return { id, scheduled_for: SAME_TIME, manual: false, hook: false, actor: null, outcome, reason: null, run_id, created_at: SAME_TIME, handled_at: SAME_TIME };
}

const fires: CronFire[] = [
  fire(1, "started", 41),
  fire(2, "quiet", 42),
  fire(3, "busy", null),
  fire(4, "missed", null),
  fire(5, null, null),
];
const job = { name: "nightly" } as CronJob;

function screenWidth(phone: boolean) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: phone, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
}

function renderFires(locale: "en" | "vi") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "en" ? en : vi_} timeZone="UTC">
      <TooltipProvider>
        <FiresTable project="northwind" job={job} fires={fires} />
      </TooltipProvider>
    </NextIntlClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe.each([
  ["en", "Run "],
  ["vi", "Run "],
] as const)("fires history in %s", (locale, runName) => {
  it("phone: links each fire with a run_id, quiet ones too, and no other", () => {
    screenWidth(true);
    renderFires(locale);
    const items = within(screen.getByRole("list")).getAllByRole("listitem");
    const hrefs = items.map((item) => within(item).queryByRole("link")?.getAttribute("href") ?? null);
    expect(hrefs).toEqual(["/p/northwind/runs/41", "/p/northwind/runs/42", null, null, null]);
    for (const item of items) expect(item.querySelectorAll("a a")).toHaveLength(0);
    expect(items[1].getAttribute("data-fire-id")).toBe("2");
  });

  it("phone: two fires at the same time have distinct accessible names with the run number", () => {
    screenWidth(true);
    renderFires(locale);
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(2);
    const names = links.map((link) => link.textContent);
    expect(names[0]).toContain(`${runName}41`);
    expect(names[1]).toContain(`${runName}42`);
    expect(new Set(names).size).toBe(2);
    expect(screen.getByRole("link", { name: new RegExp(`${runName}42`) })).toHaveAttribute("href", "/p/northwind/runs/42");
  });

  it("phone: keeps the number and the outcome text in the meta line", () => {
    screenWidth(true);
    renderFires(locale);
    const items = within(screen.getByRole("list")).getAllByRole("listitem");
    expect(items[0].textContent).toContain("#41");
    expect(items[2].textContent).not.toContain("#");
  });

  it("desktop: the table keeps one run link per fire with a run_id", () => {
    screenWidth(false);
    renderFires(locale);
    expect(screen.queryByRole("list")).toBeNull();
    const links = screen.getAllByTestId("cron-run-link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual(["/p/northwind/runs/41", "/p/northwind/runs/42"]);
    expect(screen.getAllByRole("link")).toHaveLength(2);
    for (const row of screen.getAllByRole("row")) expect(row.querySelectorAll("a a")).toHaveLength(0);
  });
});

it("names a fire of the job's webhook as Webhook, not a run now press", () => {
  screenWidth(false);
  render(
    <NextIntlClientProvider locale="en" messages={en} timeZone="UTC">
      <TooltipProvider>
        <FiresTable project="northwind" job={job} fires={[{ ...fire(6, "started", 43), manual: true, hook: true }, fire(7, null, null)]} />
      </TooltipProvider>
    </NextIntlClientProvider>,
  );
  expect(screen.getByText("Webhook")).toBeInTheDocument();
  expect(screen.queryByText(/Run now by/)).toBeNull();
  expect(screen.getByText("Scheduled")).toBeInTheDocument();
});
