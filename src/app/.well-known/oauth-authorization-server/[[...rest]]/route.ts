import { mcpOrg } from "@/lib/mcp/http";
import { authorizationServerMetadata, metadataResponse, preflight } from "@/lib/mcp/oauth";

export const dynamic = "force-dynamic";

/** RFC 8414: the organization's authorization server for assistants. */
export async function GET() {
  return metadataResponse(authorizationServerMetadata((await mcpOrg()).issuer));
}

export const OPTIONS = preflight;
