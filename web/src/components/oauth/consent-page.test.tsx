// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import { renderVi } from "@/test/render";

import { ConsentPage } from "./consent-page";

const api = vi.hoisted(() => ({
  viewStatus: 200,
  posted: [] as unknown[],
  redirectTo: "http://localhost:33418/callback?code=evc_x&state=s1",
}));

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async (request) => {
        const path = new URL(request.url).pathname;
        if (path === "/v1/auth/web/csrf") return Response.json({ csrf: "csrf-1", header: "X-Evo-CSRF" });
        if (path === "/v1/oauth/consent" && request.method === "GET") {
          if (api.viewStatus !== 200) return Response.json({ error: "invalid_request" }, { status: api.viewStatus });
          return Response.json({
            client_id: "https://claude.ai/oauth/client.json",
            client_host: "claude.ai",
            client_name: "Claude",
            redirect_uri: "http://localhost:33418/callback",
            redirect_host: "localhost",
            loopback_only: true,
            login: "lumen-ops",
            sink: "northwind",
            resource: "https://hub.example.org/mcp",
          });
        }
        if (path === "/v1/oauth/consent") {
          api.posted.push(await request.json());
          return Response.json({ redirect_to: api.redirectTo });
        }
        return Response.json({ error: "not_found", message: "no" }, { status: 404 });
      },
    }),
}));

const assign = vi.fn();

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  renderVi(
    <QueryClientProvider client={client}>
      <ConsentPage request="signed.req" hubName="Northwind hub" logoUrl={null} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.viewStatus = 200;
  api.posted = [];
  api.redirectTo = "http://localhost:33418/callback?code=evc_x&state=s1";
  assign.mockReset();
  Object.defineProperty(window, "location", { value: { assign, origin: "http://hub.test" }, configurable: true });
});

describe("ConsentPage", () => {
  it("names the client by its host, the member, the sink and the reach of the grant", async () => {
    setup();
    expect((await screen.findByTestId("consent-client-host")).textContent).toBe("claude.ai");
    expect(screen.getByTestId("consent-login").textContent).toBe("lumen-ops");
    expect(screen.getByTestId("consent-sink").textContent).toBe("northwind");
    expect(screen.getByTestId("consent-scope").textContent).toContain("lumen-ops");
  });

  it("approves and goes back to the client's redirect URI", async () => {
    setup();
    await userEvent.click(await screen.findByTestId("consent-approve"));
    await waitFor(() => expect(assign).toHaveBeenCalledWith(api.redirectTo));
    expect(api.posted).toEqual([{ request: "signed.req", approve: true }]);
  });

  it("denies and goes back with the refusal the hub gave", async () => {
    api.redirectTo = "http://localhost:33418/callback?error=access_denied&state=s1";
    setup();
    await userEvent.click(await screen.findByTestId("consent-deny"));
    await waitFor(() => expect(assign).toHaveBeenCalledWith(api.redirectTo));
    expect(api.posted).toEqual([{ request: "signed.req", approve: false }]);
  });

  it("does not follow a target that is not http or https", async () => {
    api.redirectTo = "javascript:alert(1)";
    setup();
    await userEvent.click(await screen.findByTestId("consent-approve"));
    await waitFor(() => expect(api.posted).toHaveLength(1));
    expect(assign).not.toHaveBeenCalled();
  });

  it("sends a visitor who is not signed in to /login with the way back", async () => {
    api.viewStatus = 401;
    setup();
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/login?next=%2Foauth%2Fconsent%3Frequest%3Dsigned.req"));
  });

  it("says when the request is no longer valid", async () => {
    api.viewStatus = 400;
    setup();
    expect(await screen.findByTestId("consent-invalid")).toBeTruthy();
  });
});
