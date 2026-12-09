import { mcpOrg, oauthDeps } from "@/lib/mcp/http";
import { preflight, register } from "@/lib/mcp/oauth";

/** RFC 7591 dynamic client registration, for public clients. */
export async function POST(req: Request) {
  return register(req, oauthDeps(await mcpOrg()));
}

export const OPTIONS = preflight;
