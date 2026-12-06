import { defineConfig, devices } from "@playwright/test";

import {
  ADMIN_LOGIN,
  API_PORT,
  API_URL,
  BASE_URL,
  DEPLOYED_BASE_URL,
  STACK_PORT,
  STACK_URL,
  WEB_ORIGIN,
  WEB_PORT,
} from "./e2e/support/env";

const python = process.env.PYTHON ?? "python3";
const reuse = process.env.E2E_REUSE_SERVERS === "1";
const chrome = { ...devices["Desktop Chrome"], locale: "vi-VN", timezoneId: "Asia/Ho_Chi_Minh" };
const firefox = { ...devices["Desktop Firefox"], locale: "vi-VN", timezoneId: "Asia/Ho_Chi_Minh" };
const HUB_SETTINGS = /branding\.spec\.ts$/;

export default defineConfig({
  testDir: "./e2e",
  outputDir: "./test-results",
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  failOnFlakyTests: Boolean(process.env.CI),
  workers: process.env.CI ? 2 : 4,
  timeout: 30_000,
  expect: { timeout: 10_000 },
  reporter: process.env.CI ? [["list"], ["github"], ["html", { open: "never" }]] : [["list"]],
  use: {
    baseURL: BASE_URL,
    reducedMotion: "reduce", // menus and sheets open without animating, so clicks and axe see settled UI
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: DEPLOYED_BASE_URL
    ? [
        {
          name: "deployed",
          grep: /@deployed/,
          use: { ...chrome, storageState: process.env.EVO_E2E_STORAGE_STATE },
        },
      ]
    : [
        { name: "hub-settings", use: chrome, testMatch: HUB_SETTINGS },
        { name: "chromium", use: chrome, testIgnore: HUB_SETTINGS, dependencies: ["hub-settings"] },
        // The web terminal also in Firefox: its websocket under connect-src 'self', and WebAssembly under the CSP.
        { name: "firefox", use: firefox, testMatch: /terminal\.spec\.ts$/ },
      ],
  webServer: DEPLOYED_BASE_URL
    ? undefined
    : [
        {
          command: `${python} e2e/hub_stack.py`,
          url: `${STACK_URL}/health`,
          env: {
            E2E_API_PORT: String(API_PORT),
            E2E_STACK_PORT: String(STACK_PORT),
            E2E_WEB_ORIGIN: WEB_ORIGIN,
            E2E_ADMIN_LOGIN: ADMIN_LOGIN,
          },
          timeout: 120_000,
          gracefulShutdown: { signal: "SIGTERM", timeout: 30_000 },
          reuseExistingServer: reuse,
          stdout: "pipe",
        },
        {
          command: "pnpm build && pnpm start",
          url: `${WEB_ORIGIN}/login`,
          env: {
            EVO_HUB_API_INTERNAL_URL: API_URL,
            PORT: String(WEB_PORT),
            HOSTNAME: "localhost",
            NEXT_TELEMETRY_DISABLED: "1",
            EVO_WEB_FIXTURES: "1", // the routes of the tests' fixtures, such as the core plugin notes' page
          },
          timeout: 300_000,
          gracefulShutdown: { signal: "SIGTERM", timeout: 10_000 },
          reuseExistingServer: reuse,
        },
      ],
});
