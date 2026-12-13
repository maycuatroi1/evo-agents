// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, within } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import { renderVi } from "@/test/render";

import { ProjectSettings } from "./project-settings-page";

const api = vi.hoisted(() => ({ answers: {} as Record<string, unknown> }));

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async (request) => {
        const path = new URL(request.url).pathname;
        if (!(path in api.answers)) return Response.json({ error: "not_found", message: "no such thing" }, { status: 404 });
        return Response.json(api.answers[path]);
      },
    }),
}));

vi.mock("next/navigation", () => ({ usePathname: () => "/p/demo/settings", useRouter: () => ({ push: vi.fn() }) }));

beforeAll(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

const SETUP_IDS = ["srs", "merge_queue", "releases", "cron_jobs", "browser", "curator", "goals", "problems", "opportunities", "signals", "rules", "skills", "memories", "plans", "kg"];

function project(role: string | null) {
  return {
    name: "demo",
    role,
    max_level: "internal",
    levels: ["public", "internal"],
    locations: ["eu"],
    default_label: { level: "internal" },
    repos: [{ name: "shop", default_branch: "main", origin: "git@example.test:shop.git", path: "/srv/shop" }],
    sinks: [{ id: "web", kind: "claude", clearance: { level: "internal", location: "eu" } }],
    harness: { name: "demo-harness", workspace: "/srv", path: "harness" },
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-02T00:00:00Z",
  };
}

function show(role: string | null) {
  api.answers = {
    "/v1/projects/demo": project(role),
    "/v1/projects/demo/output-settings": { tool_images: true, max_file_bytes: 1048576, max_outputs: 20, max_run_bytes: 10485760 },
    "/v1/projects/demo/plugins": [{ name: "canvas", enabled: true }, { name: "tasks", enabled: false }],
    "/v1/projects/demo/browser-identities": [{ id: 1 }],
    "/v1/projects/demo/cron-jobs": [{ name: "nightly", paused: true }, { name: "weekly", paused: false }],
    "/v1/features": {
      features: [
        { id: "chats", layers: ["instance", "project"], enabled: true },
        { id: "kg", layers: ["instance", "project"], enabled: true },
      ],
      projects: [{ project: "demo", values: { chats: false, kg: false } }],
    },
    "/v1/projects/demo/setup": {
      project: "demo",
      features: SETUP_IDS.map((id) => ({ id, ready: !["merge_queue", "releases", "rules"].includes(id) })),
    },
  };
  renderVi(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ProjectSettings name="demo" initialError={null} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.answers = {};
});

describe("ProjectSettings", () => {
  it("keeps the label ladder, repos, sinks, harness folder and run outputs here", async () => {
    show("writer");
    expect(await screen.findByTestId("label-ladder")).toBeInTheDocument();
    expect(screen.getByText("shop")).toBeInTheDocument();
    expect(screen.getByText("web")).toBeInTheDocument();
    expect(screen.getByText("harness")).toBeInTheDocument();
    expect(await screen.findByTestId("project-output-settings")).toBeInTheDocument();
  });

  it("shows plugins, browser identities, cron jobs and features of the project to its admin", async () => {
    show("admin");
    const tools = await screen.findByTestId("project-admin-tools");
    expect(await within(tools).findByTestId("admin-plugins")).toHaveTextContent("1 bật trên 2");
    expect(within(tools).getByTestId("admin-plugins").querySelector("a")).toHaveAttribute("href", "/p/demo/plugins");
    expect(await within(tools).findByText("1 danh tính")).toBeInTheDocument();
    expect(await within(tools).findByText("2 job, 1 tạm dừng")).toBeInTheDocument();
    expect(await within(tools).findByText("Chat tắt, Knowledge graph tắt")).toBeInTheDocument();
  });

  it("lists to its admin the features the project has not set up, with a web link or a command to copy", async () => {
    show("admin");
    const setup = await screen.findByTestId("project-setup");
    await within(setup).findAllByTestId("setup-step");
    const steps = within(setup).getAllByTestId("setup-step");
    expect(steps.map((step) => step.getAttribute("data-feature"))).toEqual(["merge_queue", "releases", "rules", "kg"]);
    expect(within(steps[0]).getByRole("link", { name: "Chính sách merge" })).toHaveAttribute("href", "/p/demo/merge-queue/policy");
    expect(steps[1]).toHaveTextContent("evo-agents hub release set --project demo");
    expect(within(steps[1]).getByRole("button", { name: "Sao chép evo-agents hub release set --project demo" })).toBeInTheDocument();
    expect(steps[3]).toHaveTextContent("Admin của hub bật nó cho dự án này.");
    expect(within(setup).getAllByTestId("setup-machine")[0]).toHaveTextContent("evo-agents hub sessions backfill --project demo");
  });

  it("gives a writer and a reader the read-only part and no admin tools", async () => {
    show("reader");
    expect(await screen.findByTestId("label-ladder")).toBeInTheDocument();
    expect(screen.queryByTestId("project-admin-tools")).toBeNull();
    expect(screen.queryByTestId("project-setup")).toBeNull();
    expect(await screen.findByTestId("project-tool-images")).toBeDisabled();
  });
});
