import { mcpOrg, oauthDeps } from "@/lib/mcp/http";
import { preflight, token } from "@/lib/mcp/oauth";

export async function POST(req: Request) {
  return token(req, oauthDeps(await mcpOrg()));
}

export const OPTIONS = preflight;
