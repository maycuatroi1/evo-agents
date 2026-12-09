import { mcpOrg } from "@/lib/mcp/http";
import { metadataResponse, preflight, protectedResourceMetadata } from "@/lib/mcp/oauth";

export const dynamic = "force-dynamic";

/** RFC 9728: where an assistant learns which authorization server guards /mcp; served at the root and under /mcp. */
export async function GET() {
  return metadataResponse(protectedResourceMetadata((await mcpOrg()).issuer));
}

export const OPTIONS = preflight;
