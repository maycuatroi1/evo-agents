import { sign } from "./hmac";

// The hub endpoints the app consumes, as contracts/hub-seam.json lists them.

export interface AppSession {
  token: string;
  token_id: number;
  login: string;
  admin: boolean;
  expires_at: string;
}

export interface Identity {
  subject: string;
  login: string;
  /** The person's full name from the sign-in (OIDC `name`), shown in the app; never sent to the hub. */
  name?: string;
}

export class HubError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export interface HubClientOptions {
  hubUrl: string;
  appName: string;
  appSecret: string;
  fetch?: typeof fetch;
  now?: () => number;
}

/** Trade an enterprise identity for the hub session of that one member: POST /v1/auth/app-session. */
export async function exchangeAppSession(opts: HubClientOptions, who: Identity): Promise<AppSession> {
  const body = JSON.stringify({ app: opts.appName, subject: who.subject, login: who.login });
  const timestamp = String(Math.floor((opts.now?.() ?? Date.now()) / 1000));
  const res = await (opts.fetch ?? fetch)(`${opts.hubUrl}/v1/auth/app-session`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Evo-App-Timestamp": timestamp,
      "X-Evo-App-Signature": sign(opts.appSecret, timestamp, body),
    },
    body,
  });
  if (!res.ok) throw new HubError(res.status, `the hub refused the app session (${res.status})`);
  return (await res.json()) as AppSession;
}

/** Call the hub as the signed-in person: the session token goes in Authorization, nothing else leaves the server. */
export function hubFetch(hubUrl: string, token: string, path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${token}`);
  return fetch(`${hubUrl}${path}`, { ...init, headers, redirect: "manual" });
}
