import { createHash } from "node:crypto";
import type { Connector } from "./registry";

// The deterministic stand-in of a connector without a key: the same prompt gives the same answer, nothing is sent
// anywhere, and the URL says it is a sandbox result. The whole flow runs on a dev or demo machine with it.

export interface SandboxResult {
  text: string;
  url: string | null;
  contentType: string | null;
  seed: string;
}

const EXT = { image: ["png", "image/png"], video: ["mp4", "video/mp4"], audio: ["mp3", "audio/mpeg"] } as const;

export function sandboxResult(c: Connector, model: string, prompt: string): SandboxResult {
  const seed = createHash("sha256").update(`${c.id}\n${model}\n${prompt}`).digest("hex").slice(0, 12);
  const first = prompt.trim().split(/\s+/).slice(0, 12).join(" ");
  if (c.route === "hub") {
    return { text: `[sandbox ${c.name} ${seed}] Three options for: ${first}\n1. Option A\n2. Option B\n3. Option C`, url: null, contentType: null, seed };
  }
  const output = c.models.find((m) => m.id === model)?.output ?? "image";
  const [ext, contentType] = EXT[output];
  return { text: `[sandbox ${c.name} ${seed}] ${output} for: ${first}`, url: `sandbox://${c.id}/${seed}.${ext}`, contentType, seed };
}
