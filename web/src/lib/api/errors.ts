export type ApiErrorInfo = {
  status: number;
  code: string;
  message: string;
  requestId: string | null;
  detail?: unknown[];
};

export type ErrorKind = "unauthorized" | "forbidden" | "not_found" | "server" | "network" | "client";

export class ApiError extends Error {
  readonly info: ApiErrorInfo;

  constructor(info: ApiErrorInfo) {
    super(`${info.status || "network"} ${info.code}: ${info.message}`);
    this.name = "ApiError";
    this.info = info;
  }

  get status(): number {
    return this.info.status;
  }

  get kind(): ErrorKind {
    return errorKind(this.info.status);
  }
}

export function errorKind(status: number): ErrorKind {
  if (status === 0) return "network";
  if (status === 401) return "unauthorized";
  if (status === 403) return "forbidden";
  if (status === 404) return "not_found";
  if (status >= 500) return "server";
  return "client";
}

function field(body: unknown, key: string): string | null {
  if (typeof body !== "object" || body === null || !(key in body)) return null;
  const value = (body as Record<string, unknown>)[key];
  return typeof value === "string" && value.length > 0 ? value : null;
}

function details(body: unknown): unknown[] | null {
  if (typeof body !== "object" || body === null || !("detail" in body)) return null;
  const value = (body as Record<string, unknown>).detail;
  return Array.isArray(value) && value.length > 0 ? value : null;
}

const CLI_HINT = /\s*[(`]+evo-agents (?:hub|worker)\b[^`)]*[`)]+/g;

export function withoutCli(text: string): string {
  return text.replace(CLI_HINT, "").replace(/\s+([,;.:])/g, "$1");
}

export function fromResponse(response: Response, body: unknown): ApiError {
  const detail = details(body);
  return new ApiError({
    status: response.status,
    code: field(body, "error") ?? `http_${response.status}`,
    message: withoutCli(field(body, "message") ?? "") || (response.statusText || `HTTP ${response.status}`),
    requestId: field(body, "request_id") ?? response.headers.get("x-request-id"),
    ...(detail ? { detail } : {}),
  });
}

export function networkError(cause: unknown): ApiError {
  const message = cause instanceof Error ? cause.message : String(cause);
  return new ApiError({ status: 0, code: "network", message, requestId: null });
}

export function isApiError(value: unknown): value is ApiError {
  return value instanceof ApiError;
}

export function toInfo(error: unknown): ApiErrorInfo {
  return isApiError(error) ? { ...error.info } : networkError(error).info;
}
