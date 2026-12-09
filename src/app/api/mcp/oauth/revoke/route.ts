import { mcpOrg, oauthDeps } from "@/lib/mcp/http";
import { preflight, revoke } from "@/lib/mcp/oauth";

export async function POST(req: Request) {
  return revoke(req, oauthDeps(await mcpOrg()));
}

export const OPTIONS = preflight;
