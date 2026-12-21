import { NextResponse, type NextRequest } from "next/server";

import { CONSENT_PATH, hasSession, isPublicPath, PRODUCT_PATH, SESSION_COOKIE } from "@/lib/config";
import { loginHref, returnPath } from "@/lib/return-path";
import { contentSecurityPolicy, createNonce, STATIC_SECURITY_HEADERS } from "@/lib/security";

export const RUN_STREAM = /^\/v1\/projects\/[^/]+\/runs\/[0-9]+\/stream$/;
export const CHAT_STREAM = /^\/v1\/chats\/[0-9]+\/stream$/;

export function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl;
  if (RUN_STREAM.test(pathname) || CHAT_STREAM.test(pathname)) {
    const headers = new Headers(request.headers);
    headers.set("accept-encoding", "identity");
    return NextResponse.next({ request: { headers } });
  }
  const nonce = createNonce();
  const forwardedProto = request.headers.get("x-forwarded-proto");
  const https = (forwardedProto ?? request.nextUrl.protocol.replace(":", "")) === "https";
  const csp = contentSecurityPolicy({ nonce, dev: process.env.NODE_ENV === "development", https });

  const guest = !hasSession(request.cookies.get(SESSION_COOKIE)?.value);
  let response: NextResponse;
  if (guest && pathname !== "/" && !isPublicPath(pathname)) {
    const next = pathname === CONSENT_PATH ? returnPath(pathname + request.nextUrl.search) : null;
    response = NextResponse.redirect(new URL(loginHref(next), request.url));
  } else {
    const headers = new Headers(request.headers);
    headers.set("x-nonce", nonce);
    headers.set("content-security-policy", csp); // Next.js reads the nonce for its own scripts from here
    response =
      guest && pathname === "/"
        ? NextResponse.rewrite(new URL(PRODUCT_PATH, request.url), { request: { headers } })
        : NextResponse.next({ request: { headers } });
  }
  response.headers.set("Content-Security-Policy", csp);
  for (const { key, value } of STATIC_SECURITY_HEADERS) response.headers.set(key, value);
  return response;
}

export const config = {
  matcher: [
    {
      source:
        "/((?!v1/|mcp|_next/static|_next/image|favicon.ico|icon.svg|icon-192.png|icon-512.png|apple-icon.png|manifest.webmanifest|robots.txt|sw.js|product/|provider-logos/).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
    // The run and chat streams, for their encoding only (see above).
    "/v1/projects/:project/runs/:id/stream",
    "/v1/chats/:id/stream",
  ],
};
