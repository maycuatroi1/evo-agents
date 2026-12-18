// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { renderVi } from "@/test/render";

import { ProviderCard } from "./provider-card";
import type { ProviderCardData } from "./provider-cards";
import type { Account } from "./queries";

const NOW = Date.parse("2026-12-18T07:30:00Z");

const ACCOUNT: Account = {
  name: "zai-glm",
  env_var: "gateway:zai",
  provider: "other",
  category: "model",
  auth: "token",
  projects: ["evo-agents"],
  workers: [],
  pools: [],
  weight: 1,
  priority: 0,
  paused_at: null,
  cooldown_until: null,
  cooldown_reason: null,
  last_leased_at: null,
  expires_at: null,
  state: "ready",
  last_usage: null,
  last_usage_at: null,
  runs_24h: 0,
  runs_7d: 0,
  cost_24h_usd: 0,
  cost_7d_usd: 0,
  held_by: [],
  shares: [],
  cost_by_principal: [],
  gateway: {
    provider: "zai",
    prefix: "zai",
    base_url_host: "api.z.ai",
    api_format: "anthropic",
    models: 13,
    status: "ok",
    reason: null,
  },
};

const ACTIONS = {
  onAdd: vi.fn(),
  onEdit: vi.fn(),
  onPause: vi.fn(),
  onRenew: vi.fn(),
  onKey: vi.fn(),
  onDelete: vi.fn(),
  onBudget: vi.fn(),
};

function card(models: string[]): ProviderCardData {
  return {
    id: "zai",
    entry: {
      id: "zai",
      alias: "zai",
      name: "Z.AI",
      group: "regional",
      color: "#2563EB",
      text_icon: "ZA",
      website: "https://z.ai/model-api",
      key_hint: "",
      base_url: "https://api.z.ai/api/anthropic/v1",
      api_format: "anthropic",
      default_model: "glm-5.3",
      key_required: true,
      free: false,
      via: "gateway",
    },
    accounts: [ACCOUNT],
    keys: new Map(),
    models,
  };
}

function renderCard(models: string[]) {
  return renderVi(
    <QueryClientProvider client={new QueryClient()}>
      <ProviderCard card={card(models)} shared={new Set()} now={NOW} {...ACTIONS} />
    </QueryClientProvider>,
  );
}

describe("the models listed on a provider card", () => {
  it("shows all 13 models instead of hiding a lone last model behind a toggle", () => {
    const models = [
      "glm-4.5",
      "glm-4.5-air",
      "glm-4.6",
      "glm-4.7",
      "glm-5",
      "glm-5-turbo",
      "glm-5.1",
      "glm-5.2",
      "glm-5.3",
      "glm-5.3-flash",
      "glm-5.3-flashx",
      "glm-5.3-flashx-legal",
      "glm-5.4",
    ];
    renderCard(models);
    expect(screen.getAllByTestId("provider-card-model").map((node) => node.textContent)).toEqual(models);
    expect(screen.queryByTestId("provider-card-models-toggle")).toBeNull();
  });

  it("folds lists past 13 models behind a toggle that reveals every model and collapses back", () => {
    const models = Array.from({ length: 15 }, (_, index) => `model-${index + 1}`);
    renderCard(models);
    expect(screen.getAllByTestId("provider-card-model")).toHaveLength(12);
    const toggle = screen.getByTestId("provider-card-models-toggle");
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveTextContent("Hiện thêm 3 mô hình");

    fireEvent.click(toggle);
    expect(screen.getAllByTestId("provider-card-model").map((node) => node.textContent)).toEqual(models);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(toggle).toHaveTextContent("Thu gọn");

    fireEvent.click(toggle);
    expect(screen.getAllByTestId("provider-card-model")).toHaveLength(12);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
  });
});
