import type { Locator, Page } from "@playwright/test";

import { STACK_URL } from "./env";

export type FakeBrowserEvent = { type: string } & Record<string, unknown>;

export type FakeBrowserState = {
  connected: boolean;
  attaches: number;
  refused: (number | string | null)[];
  closed: number | string | null;
  mode: "agent" | "human";
  active: string;
  views: { viewing: boolean; login: boolean }[];
  screens: { seq: number; tab: string }[];
  acks: number[];
  inputs: FakeBrowserEvent[];
  notices: string[];
};

export const NORTHWIND = { id: "northwind", url: "https://northwind.example/orders", title: "Northwind orders" };
export const LUMEN = { id: "lumen", url: "https://lumen.example/", title: "Lumen" };
export const PAGE_SIZE = { width: 1280, height: 800 };

async function control<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
  const response = await fetch(`${STACK_URL}${path}`, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`hub_stack ${path}: ${response.status} ${await response.text()}`);
  return (await response.json()) as T;
}

export async function startFakeBrowser(runId: number, workerToken: string): Promise<void> {
  await control("POST", "/browser/worker", { run_id: runId, token: workerToken });
}

export function fakeBrowser(runId: number): Promise<FakeBrowserState> {
  return control("GET", `/browser/worker/${runId}`);
}

export async function endFakeBrowser(runId: number, how: "drop" | "resume" | "close"): Promise<void> {
  await control("POST", "/browser/worker/end", { run_id: runId, how });
}

export async function inputsOf(runId: number, type: string): Promise<FakeBrowserEvent[]> {
  return (await fakeBrowser(runId)).inputs.filter((event) => event.type === type);
}

export async function middleColour(canvas: Locator): Promise<[number, number, number]> {
  return canvas.evaluate((element: HTMLCanvasElement) => {
    const context = element.getContext("2d");
    if (!context || element.width === 0) return [0, 0, 0] as [number, number, number];
    const [r, g, b] = context.getImageData(Math.floor(element.width / 2), Math.floor(element.height / 2), 1, 1).data;
    return [r, g, b] as [number, number, number];
  });
}

export async function shownTab(canvas: Locator): Promise<"northwind" | "lumen" | null> {
  const [r, , b] = await middleColour(canvas);
  if (b > r + 80) return "northwind";
  if (r > b + 80) return "lumen";
  return null;
}

export async function browserCloseCode(page: Page, project: string, runId: number): Promise<{ code: number; reason: string }> {
  return page.evaluate(
    async ({ project, runId }) => {
      const { csrf } = (await (await fetch("/v1/auth/web/csrf")).json()) as { csrf: string };
      const scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
      const socket = new WebSocket(`${scheme}//${window.location.host}/v1/projects/${encodeURIComponent(project)}/runs/${runId}/browser`);
      return new Promise<{ code: number; reason: string }>((resolve) => {
        socket.onopen = () => socket.send(JSON.stringify({ csrf }));
        socket.onclose = (event) => resolve({ code: event.code, reason: event.reason });
      });
    },
    { project, runId },
  );
}

export async function pictureBox(canvas: Locator): Promise<{ left: number; top: number; width: number; height: number }> {
  return canvas.evaluate((element: HTMLCanvasElement) => {
    const box = element.getBoundingClientRect();
    const scale = Math.min(box.width / element.width, box.height / element.height);
    const width = element.width * scale;
    const height = element.height * scale;
    return { left: box.left + (box.width - width) / 2, top: box.top + (box.height - height) / 2, width, height };
  });
}
