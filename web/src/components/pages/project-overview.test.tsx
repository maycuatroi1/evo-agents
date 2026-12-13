// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import { renderVi } from "@/test/render";

import { ProjectOverview } from "./project-overview";

const api = vi.hoisted(() => ({ project: {} as Record<string, unknown> }));

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async () => Response.json(api.project),
    }),
}));

vi.mock("next/navigation", () => ({ usePathname: () => "/p/demo", useRouter: () => ({ push: vi.fn() }) }));

function project(extra: Record<string, unknown> = {}) {
  return {
    name: "demo",
    role: "writer",
    max_level: "internal",
    levels: ["public", "internal"],
    locations: [],
    default_label: {},
    repos: [],
    sinks: [],
    harness: null,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    ...extra,
  };
}

function show(extra: Record<string, unknown> = {}) {
  api.project = project(extra);
  renderVi(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ProjectOverview name="demo" initialError={null} status={<p data-testid="status-slot">status</p>} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.project = {};
});

describe("ProjectOverview", () => {
  it("shows the state of the project and sends configuration to the settings page", async () => {
    show();
    expect(await screen.findByRole("heading", { level: 1, name: "demo" })).toBeInTheDocument();
    expect(screen.getByTestId("status-slot")).toBeInTheDocument();
    expect(screen.getByTestId("project-settings-link")).toHaveAttribute("href", "/p/demo/settings");
    expect(screen.queryByTestId("label-ladder")).toBeNull();
    expect(screen.queryByTestId("project-output-settings")).toBeNull();
  });

  it("tells a hub admin without a grant that the content is unreadable, and shows no status", async () => {
    show({ role: null, max_level: null });
    expect(await screen.findByRole("heading", { level: 1, name: "demo" })).toBeInTheDocument();
    expect(screen.getByText(/không có vai trò/i)).toBeInTheDocument();
    expect(screen.queryByTestId("status-slot")).toBeNull();
  });
});
