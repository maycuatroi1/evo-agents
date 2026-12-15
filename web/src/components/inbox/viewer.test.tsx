// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";

import { queryKeys } from "@/lib/queries";

import { useInboxViewer } from "./hooks";

const TOKEN = { id: 1, kind: "web", host: null, created_at: "", last_used_at: null, expires_at: "" };

function viewer(showSandbox: boolean) {
  const client = new QueryClient();
  client.setQueryData(queryKeys.whoami, {
    login: "ann",
    admin: false,
    show_sandbox: showSandbox,
    token: TOKEN,
    grants: [
      { project: "atlas", role: "admin", max_level: "internal", sandboxed: false, archived: false },
      { project: "old", role: "admin", max_level: "internal", sandboxed: false, archived: true },
      { project: "lab", role: "writer", max_level: "internal", sandboxed: true, archived: false },
      { project: "old-lab", role: "writer", max_level: "internal", sandboxed: true, archived: true },
    ],
  });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return renderHook(() => useInboxViewer(), { wrapper }).result.current;
}

describe("archived projects in the inbox filter", () => {
  it("leaves archived projects out, and sandbox ones unless Show sandbox is on", () => {
    expect(viewer(false)).toMatchObject({ projects: ["atlas"], adminOf: ["atlas"] });
    expect(viewer(true).projects).toEqual(["atlas", "lab"]);
  });

  it("keeps archived projects out of the lists for both settings of Show sandbox (archived)", () => {
    for (const show of [false, true]) expect(viewer(show).projects).not.toContain("old");
  });
});
