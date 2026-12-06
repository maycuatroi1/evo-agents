import { httpsLink } from "@/lib/https-link";

export const ANSWER_BRIDGE = "evo-answer/1";
export const ANSWER_HEIGHT = { min: 120, max: 1600, initial: 320 };
export const MAX_PROMPT_CHARS = 4000; // chats.MAX_ANSWER_PROMPT_CHARS of the hub
export const PROMPTS_PER_WINDOW = 6;
export const PROMPT_WINDOW_MS = 60_000;
const MAX_ID_CHARS = 100;

export type AnswerErrorCode =
  | "unsupported_bridge"
  | "invalid_request"
  | "unknown_method"
  | "invalid_params"
  | "busy"
  | "rate_limited"
  | "hub_refused"
  | "hub_unavailable";

export class AnswerError extends Error {
  constructor(
    readonly code: AnswerErrorCode,
    message: string,
    readonly status?: number,
  ) {
    super(message);
    this.name = "AnswerError";
  }
}

export type AnswerTheme = "light" | "dark";
export type AnswerContext = { bridge: typeof ANSWER_BRIDGE; theme: AnswerTheme; locale: string };
export type AnswerRequest = { id: string | number; method: string; params: Record<string, unknown> };

export const ANSWER_METHODS = ["context", "resize", "sendPrompt", "openLink"] as const;
export type AnswerMethod = (typeof ANSWER_METHODS)[number];

export type AnswerHost = {
  context: () => AnswerContext;
  resize: (height: number) => void;
  sendPrompt: (text: string) => Promise<{ message_id: number }>;
  openLink: (url: string) => void;
  limiter: PromptLimiter;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function readAnswerRequest(data: unknown): AnswerRequest | null | { id: string | number | null; error: AnswerError } {
  if (!isRecord(data) || typeof data.bridge !== "string" || !data.bridge.startsWith("evo-answer/")) return null;
  const id = typeof data.id === "string" || typeof data.id === "number" ? data.id : null;
  if (data.bridge !== ANSWER_BRIDGE) {
    return { id, error: new AnswerError("unsupported_bridge", `this hub speaks ${ANSWER_BRIDGE}, not ${data.bridge}`) };
  }
  if (id === null || (typeof id === "string" && id.length > MAX_ID_CHARS)) {
    return { id: null, error: new AnswerError("invalid_request", "a request needs an id, a string or a number") };
  }
  if (typeof data.method !== "string") return { id, error: new AnswerError("invalid_request", "a request names its method") };
  const params = data.params ?? {};
  if (!isRecord(params)) return { id, error: new AnswerError("invalid_params", "params is an object") };
  return { id, method: data.method, params };
}

export function promptText(value: unknown): string {
  const text = typeof value === "string" ? value.trim() : "";
  if (!text || [...text].length > MAX_PROMPT_CHARS) {
    throw new AnswerError("invalid_params", `text is the question, 1 to ${MAX_PROMPT_CHARS} characters after trimming`);
  }
  return text;
}

export function linkTarget(value: unknown): string {
  const url = httpsLink(value);
  if (url === null) throw new AnswerError("invalid_params", "url is an https URL, such as https://example.com/");
  return url;
}

export class PromptLimiter {
  private sent: number[] = [];
  private busy = false;

  constructor(
    private readonly limit = PROMPTS_PER_WINDOW,
    private readonly windowMs = PROMPT_WINDOW_MS,
    private readonly now: () => number = Date.now,
  ) {}

  take(): void {
    if (this.busy) throw new AnswerError("busy", "a question from this answer is being sent");
    const now = this.now();
    this.sent = this.sent.filter((at) => now - at < this.windowMs);
    if (this.sent.length >= this.limit) {
      throw new AnswerError("rate_limited", `at most ${this.limit} questions from an answer in ${this.windowMs / 1000} seconds`, 429);
    }
    this.sent.push(now);
    this.busy = true;
  }

  release(): void {
    this.busy = false;
  }
}

export function answerHeight(value: unknown): number {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) {
    throw new AnswerError("invalid_params", "height is a number of pixels");
  }
  return Math.min(ANSWER_HEIGHT.max, Math.max(ANSWER_HEIGHT.min, Math.ceil(value)));
}

function isMethod(name: string): name is AnswerMethod {
  return (ANSWER_METHODS as readonly string[]).includes(name);
}

export async function answerRequest(request: AnswerRequest, host: AnswerHost): Promise<unknown> {
  const { method, params } = request;
  if (!isMethod(method)) throw new AnswerError("unknown_method", `${ANSWER_BRIDGE} has no method ${method}`);
  switch (method) {
    case "context":
      return host.context();
    case "resize": {
      const height = answerHeight(params.height);
      host.resize(height);
      return { height };
    }
    case "openLink": {
      const url = linkTarget(params.url);
      host.openLink(url);
      return { opened: true };
    }
    case "sendPrompt": {
      const text = promptText(params.text);
      host.limiter.take();
      try {
        return await host.sendPrompt(text);
      } finally {
        host.limiter.release();
      }
    }
  }
}

export function answerReply(id: string | number | null, outcome: { result: unknown } | { error: unknown }) {
  if ("result" in outcome) return { bridge: ANSWER_BRIDGE, id, result: outcome.result ?? null };
  const error = outcome.error;
  if (error instanceof AnswerError) {
    return { bridge: ANSWER_BRIDGE, id, error: { code: error.code, message: error.message, status: error.status } };
  }
  return { bridge: ANSWER_BRIDGE, id, error: { code: "hub_unavailable", message: "the hub did not answer" } };
}
