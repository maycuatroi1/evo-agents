import { defaultRoute, type Route } from "@/lib/connectors/registry";

export const FIREFLY_KEY_VISUAL: Route = {
  slot: "visual.key_visual",
  primary: { connector: "firefly", model: "image4_standard" },
  fallback: { connector: "gptimage", model: "gpt-image-2" },
  maxLevel: "internal",
  monthlyCapUsd: 800,
};

export const fixtureRoute = (slot: string): Route => (slot === FIREFLY_KEY_VISUAL.slot ? FIREFLY_KEY_VISUAL : defaultRoute(slot));
