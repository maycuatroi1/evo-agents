import type { Page } from "@playwright/test";

import { STACK_URL } from "./env";

export type FakeTerminalState = {
  connected: boolean;
  refused: (number | string | null)[];
  closed: number | string | null;
  sizes: [number, number][];
  lines: string[];
};

async function control<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
  const response = await fetch(`${STACK_URL}${path}`, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`hub_stack ${path}: ${response.status} ${await response.text()}`);
  return (await response.json()) as T;
}

export async function startFakeTerminal(runId: number, workerToken: string): Promise<void> {
  await control("POST", "/terminal/worker", { run_id: runId, token: workerToken });
}

export function fakeTerminal(runId: number): Promise<FakeTerminalState> {
  return control("GET", `/terminal/worker/${runId}`);
}

export async function ageSessions(login: string, hours: number): Promise<number> {
  const { sessions } = await control<{ sessions: number }>("POST", "/sessions/age", { login, hours });
  return sessions;
}

export async function watchCsp(page: Page): Promise<string[]> {
  const violations: string[] = [];
  await page.exposeBinding("__reportCspViolation", (_source, text: string) => {
    violations.push(text);
  });
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (event) => {
      const report = (window as unknown as { __reportCspViolation?: (text: string) => void }).__reportCspViolation;
      report?.(`${event.effectiveDirective} blocked ${event.blockedURI}`);
    });
  });
  page.on("console", (message) => {
    if (message.type() !== "error") return;
    if (/content.security.policy|refused to (connect|load|execute|compile|evaluate)/i.test(message.text())) violations.push(message.text());
  });
  return violations;
}

export async function terminalCloseCode(page: Page, project: string, runId: number): Promise<{ code: number; reason: string }> {
  return page.evaluate(
    async ({ project, runId }) => {
      const { csrf } = (await (await fetch("/v1/auth/web/csrf")).json()) as { csrf: string };
      const scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
      const socket = new WebSocket(`${scheme}//${window.location.host}/v1/projects/${encodeURIComponent(project)}/runs/${runId}/terminal`);
      return new Promise<{ code: number; reason: string }>((resolve) => {
        socket.onopen = () => socket.send(JSON.stringify({ csrf, cols: 80, rows: 24 }));
        socket.onclose = (event) => resolve({ code: event.code, reason: event.reason });
      });
    },
    { project, runId },
  );
}
