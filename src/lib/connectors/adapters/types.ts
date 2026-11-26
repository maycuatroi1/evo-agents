import type { AdapterId } from "../registry";

// The one shape every provider adapter has. An adapter turns a prompt into the provider's own request, and the
// provider's answer into outputs: media at a URL (with the headers its download needs) or bytes in the body. A job the
// provider runs in the background comes back pending with a handle; `poll` asks again, and `webhook` reads the call a
// provider makes when it ends. Adapters hold no state and log nothing; the key comes in per call.

export interface GenerateRequest {
  model: string;
  prompt: string;
  /** 16:9, 9:16, 1:1, 4:5. */
  aspectRatio?: string;
  /** Seconds of video. */
  durationS?: number;
  /** A voice of the provider. */
  voice?: string;
  /** An https image to start from (image to video, an edit). */
  imageUrl?: string;
  /** Where the provider may call back when the job ends; the adapters that support it pass it on. */
  webhookUrl?: string;
}

export type Output =
  | { kind: "url"; url: string; contentType: string; headers?: Record<string, string> }
  | { kind: "bytes"; bytes: Uint8Array; contentType: string };

export interface Usage {
  /** What the provider counts: images, seconds, characters, compute seconds, tokens. */
  units: number;
  costUsd: number;
}

export type Step =
  | { state: "done"; outputs: Output[]; usage: Usage }
  | { state: "pending"; handle: string; progress: number | null }
  | { state: "failed"; error: string; retryable: boolean };

export type Credentials = Record<string, string>;
export type Http = typeof fetch;

export interface AdapterContext {
  credentials: Credentials;
  http: Http;
  now?: () => number;
}

export interface Adapter {
  id: AdapterId;
  submit(req: GenerateRequest, ctx: AdapterContext): Promise<Step>;
  /** Ask again about a pending job, by the handle `submit` gave. */
  poll?(handle: string, req: GenerateRequest, ctx: AdapterContext): Promise<Step>;
  /** The handle and the step a provider's webhook body says; null for a body this adapter does not read. */
  webhook?(body: unknown, req: GenerateRequest): { handle: string; step: Step } | null;
}

export class ProviderError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly retryable: boolean,
  ) {
    super(message);
  }
}
