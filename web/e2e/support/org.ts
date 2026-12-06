import { expect, type Locator, type Page } from "@playwright/test";

import { type ApiClient, call } from "../../src/lib/api/client";
import type { components } from "../../src/lib/api/schema";

import { type Account, ADMIN_ACCOUNT, bearerClient, machineToken, uniqueName } from "./hub";

type SeatAdd = components["schemas"]["SeatAdd"];
type Seat = components["schemas"]["OrgSeatView"];

async function apiAs(account: Account): Promise<ApiClient> {
  return bearerClient(await machineToken(account));
}

export async function unitByApi(prefix: string, parent = "root", kind: "team" | "cohort" = "team"): Promise<string> {
  const slug = uniqueName(prefix);
  const api = await apiAs(ADMIN_ACCOUNT);
  await call(api.POST("/v1/org/units", { body: { slug, parent, kind, name: `Unit ${slug}` } }));
  return slug;
}

export async function seatByApi(body: SeatAdd, by: Account = ADMIN_ACCOUNT): Promise<Seat> {
  const api = await apiAs(by);
  return call(api.POST("/v1/org/seats", { body }));
}

export async function endSeatByApi(id: number): Promise<void> {
  const api = await apiAs(ADMIN_ACCOUNT);
  await call(api.POST("/v1/org/seats/{seat_id}/end", { params: { path: { seat_id: id } } }));
}

export async function unseatByApi(login: string): Promise<void> {
  const api = await apiAs(ADMIN_ACCOUNT);
  const chart = await call(api.GET("/v1/org"));
  for (const seat of chart.seats.filter((held) => held.login === login && held.ended_at === null)) await endSeatByApi(seat.id);
}

export function dayFromNow(days: number): string {
  return new Date(Date.now() + days * 86_400_000).toISOString().slice(0, 10);
}

export function unitOf(page: Page, slug: string): Locator {
  return page.locator("#main").locator(`[data-testid="org-unit"][data-slug="${slug}"]`);
}

export function unitHead(page: Page, slug: string): Locator {
  return unitOf(page, slug).locator(":scope > div").first();
}

export function seatOf(page: Page, login: string, slug: string): Locator {
  return unitOf(page, slug).locator(`[data-testid="org-seat"][data-login="${login}"]`);
}

export async function menuActions(page: Page, trigger: Locator): Promise<string[]> {
  await trigger.click();
  const items = page.getByRole("menuitem");
  await items.first().waitFor();
  const ids = await items.evaluateAll((nodes) => nodes.map((node) => (node.getAttribute("data-testid") ?? "").replace(/^org-action-/, "")));
  await page.keyboard.press("Escape");
  await expect(page.getByRole("menu")).toHaveCount(0);
  await expect(trigger).toBeFocused();
  return ids;
}
