// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, screen } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { queryKeys } from "@/lib/queries";
import { renderVi } from "@/test/render";

import { AccountsPage } from "./accounts-page";
import { agentAccountKeys } from "./agent-queries";
import { accountKeys } from "./queries";
import { CREDENTIAL_TABS, credentialTabOf, DEFAULT_TAB } from "./tabs";

const search = { value: "" };

vi.mock("next/navigation", () => ({
  usePathname: () => "/credentials",
  useSearchParams: () => new URLSearchParams(search.value),
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
}));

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

beforeEach(() => {
  search.value = "";
  window.history.replaceState(null, "", "/credentials");
});

function renderPage(onAddSecret = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(accountKeys.list, []);
  client.setQueryData(["secrets", "list"], []);
  client.setQueryData(["me", "notifications", "credential-items"], { notifications: [], total: 0 });
  client.setQueryData(["me", "capacity"], { pools: [] });
  client.setQueryData(agentAccountKeys.everywhere, []);
  client.setQueryData(queryKeys.whoami, { grants: [] });
  renderVi(
    <QueryClientProvider client={client}>
      <AccountsPage initialError={null} secretsPanel={() => <div data-testid="secrets-panel" />} onAddSecret={onAddSecret} />
    </QueryClientProvider>,
  );
}

const selected = () => screen.getAllByRole("tab").find((tab) => tab.getAttribute("aria-selected") === "true")?.dataset.testid;

describe("the tabs of /credentials", () => {
  it("are Overview, Model access, Secrets, Pools and Sharing, Overview first", () => {
    expect(CREDENTIAL_TABS).toEqual(["overview", "models", "secrets", "pools", "sharing"]);
    expect(DEFAULT_TAB).toBe("overview");
    expect(credentialTabOf(null)).toBe("overview");
    expect(credentialTabOf("providers")).toBe("models");
    expect(credentialTabOf("services")).toBe("secrets");
    expect(credentialTabOf("rotation")).toBe("pools");
    expect(credentialTabOf("sharing")).toBe("sharing");
  });

  it("shows the five tabs in order with Overview open and one shared header", () => {
    renderPage();
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Tổng quan", "Truy cập model", "Secret", "Pool", "Chia sẻ"]);
    expect(selected()).toBe("accounts-tab-overview");
    expect(screen.getByTestId("credentials-overview")).toBeTruthy();
    expect(screen.getAllByTestId("accounts-add")).toHaveLength(1);
    expect(screen.getAllByTestId("accounts-access-check")).toHaveLength(1);
    expect(screen.queryByText(/Chỉ của bạn/)).toBeNull();
  });

  it("opens the tab an old ?tab= link names", () => {
    search.value = "tab=rotation";
    renderPage();
    expect(selected()).toBe("accounts-tab-pools");
  });

  it("keeps the header on every tab and writes the chosen tab into the address", () => {
    search.value = "tab=services";
    renderPage();
    expect(selected()).toBe("accounts-tab-secrets");
    expect(screen.getByTestId("secrets-panel")).toBeTruthy();
    expect(screen.getAllByTestId("accounts-add")).toHaveLength(1);
    act(() => fireEvent.click(screen.getByTestId("accounts-access-check")));
    expect(selected()).toBe("accounts-tab-pools");
    expect(window.location.search).toBe("?tab=pools");
    expect(screen.getAllByTestId("accounts-access-check")).toHaveLength(1);
  });
});
