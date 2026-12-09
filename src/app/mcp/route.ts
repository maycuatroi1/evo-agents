import { mcpOrg, serverDeps } from "@/lib/mcp/http";
import { preflight } from "@/lib/mcp/oauth";
import { handleMcp, methodNotAllowed } from "@/lib/mcp/server";
import { aiClosed } from "@/lib/tenant/approval";

export const dynamic = "force-dynamic";

/** The organization's MCP server (Streamable HTTP), for assistants connected through OAuth. */
export async function POST(req: Request) {
  const closed = await aiClosed();
  if (closed) return closed;
  return handleMcp(req, serverDeps(await mcpOrg()));
}

export const GET = methodNotAllowed;
export const DELETE = methodNotAllowed;
export const OPTIONS = preflight;
