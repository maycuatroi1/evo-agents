// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { queryKeys } from "@/lib/queries";
import { renderVi } from "@/test/render";

import { ADMIN_SECTIONS } from "./admin-nav";
import { type AdminCredential, adminKeys } from "./data";
import { AdminCredentials } from "./credentials-page";

vi.mock("next/navigation", () => ({ usePathname: () => "/admin/credentials", useRouter: () => ({ push: vi.fn() }) }));

const ROWS: AdminCredential[] = [
  {
    id: 1,
    owner: "binhna",
    agent: null,
    agent_project: null,
    name: "OPENAI_API_KEY",
    kind: "provider",
    env_var: "OPENAI_API_KEY",
    url_prefix: null,
    projects: ["evo-agents"],
    workers: [],
    pools: [],
    state: "ends-soon",
    expires_at: "2026-12-20T00:00:00Z",
    last_leased_at: null,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-02T00:00:00Z",
    shares: 2,
  },
  {
    id: 2,
    owner: null,
    agent: "reviewer",
    agent_project: "evo-agents",
    name: "GitHub deploy",
    kind: "git",
    env_var: null,
    url_prefix: "https://github.com/acme",
    projects: [],
    workers: ["worker-01"],
    pools: [],
    state: "ready",
    expires_at: null,
    last_leased_at: "2026-12-10T00:00:00Z",
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-02T00:00:00Z",
    shares: 0,
  },
];

function renderPage(admin: boolean, rows: AdminCredential[] = ROWS) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  client.setQueryData(queryKeys.whoami, { login: "binhna", admin });
  client.setQueryData(adminKeys.credentials({}), rows);
  return renderVi(
    <QueryClientProvider client={client}>
      <AdminCredentials />
    </QueryClientProvider>,
  );
}

describe("the Credentials page of Administration", () => {
  it("is a section of the admin menu", () => {
    expect(ADMIN_SECTIONS.find((section) => section.id === "credentials")?.href).toBe("/admin/credentials");
  });

  it("lists the metadata of every member's credentials, with the filters of the API and no value", () => {
    renderPage(true);
    const table = screen.getByTestId("credentials-table");
    expect(within(table).getByText("OPENAI_API_KEY", { selector: "span.font-medium" })).toBeInTheDocument();
    expect(within(table).getByText("binhna")).toBeInTheDocument();
    expect(within(table).getByText("Agent reviewer")).toBeInTheDocument();
    expect(within(table).getByText("https://github.com/acme")).toBeInTheDocument();
    expect(within(table).getByText("Sắp hết hạn")).toBeInTheDocument();
    const filters = screen.getByTestId("credential-filters");
    for (const name of ["Chủ sở hữu", "Dự án", "Loại", "Trạng thái"]) {
      expect(within(filters).getByLabelText(name)).toBeInTheDocument();
    }
    expect(screen.queryByText(/sk-|seal|value_sealed/i)).toBeNull();
  });

  it("says there is no access to a member who is not a hub admin, and reads nothing", () => {
    renderPage(false);
    expect(screen.getByTestId("credentials-no-access")).toHaveTextContent("quản trị viên hub");
    expect(screen.queryByTestId("credentials-table")).toBeNull();
  });
});
