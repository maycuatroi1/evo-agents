import path from "node:path";
import { fileURLToPath } from "node:url";

import type { NextConfig } from "next";
import createNextIntlPlugin from "next-intl/plugin";

import { MAX_ATTACHMENT_BYTES } from "./src/lib/attachments";
import { UPLOAD_PART_BYTES } from "./src/lib/kg/upload-limits";
import { STATIC_SECURITY_HEADERS } from "./src/lib/security";

const webDir = path.dirname(fileURLToPath(import.meta.url));

const apiUrl = process.env.EVO_HUB_API_INTERNAL_URL?.trim().replace(/\/+$/, "");

const fixtures = process.env.EVO_WEB_FIXTURES === "1";
const PAGE_EXTENSIONS = ["tsx", "ts", "jsx", "js"];

const nextConfig: NextConfig = {
  output: "standalone",
  outputFileTracingRoot: webDir,
  turbopack: { root: webDir },
  poweredByHeader: false,
  reactStrictMode: true,
  typedRoutes: true,
  pageExtensions: fixtures ? ["fixture.tsx", ...PAGE_EXTENSIONS] : PAGE_EXTENSIONS,
  agentRules: false, // `next dev` would otherwise write AGENTS.md and CLAUDE.md into web/
  images: { unoptimized: true },
  experimental: { proxyClientMaxBodySize: Math.max(MAX_ATTACHMENT_BYTES, UPLOAD_PART_BYTES) + 1024 * 1024 },
  async headers() {
    return [{ source: "/:path*", headers: [...STATIC_SECURITY_HEADERS] }];
  },
  async redirects() {
    return [
      { source: "/monitor", destination: "/today", permanent: false },
      { source: "/accounts", destination: "/credentials", permanent: false },
      { source: "/secrets", destination: "/credentials?tab=secrets", permanent: false },
    ];
  },
  async rewrites() {
    return apiUrl ? { beforeFiles: [{ source: "/v1/:path*", destination: `${apiUrl}/v1/:path*` }] } : [];
  },
};

export default createNextIntlPlugin("./src/i18n/request.ts")(nextConfig);
