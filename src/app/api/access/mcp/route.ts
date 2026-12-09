import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, body } from "@/lib/access/http";
import { mcpOrg } from "@/lib/mcp/http";
import { MCP_LEVELS, MCP_TOOLS, isMcpTool, type McpLevel } from "@/lib/mcp/model";
import { resourceOf } from "@/lib/mcp/oauth";
import { listConnections, loadSettings, saveSettings } from "@/lib/mcp/store";

/** The MCP connections page: the server's address, which tools are open up to which level, and every connection. */
export async function GET(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const d = db();
  const [settings, connections] = await Promise.all([loadSettings(d), listConnections(d)]);
  return NextResponse.json(
    { endpoint: resourceOf((await mcpOrg()).issuer), tools: MCP_TOOLS, levels: MCP_LEVELS, settings, connections },
    { headers: { "Cache-Control": "no-store" } },
  );
}

export async function PUT(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const b = await body(req);
  const tools = b?.tools;
  const maxLevel = b?.maxLevel;
  if (!Array.isArray(tools) || !tools.every(isMcpTool)) return bad("tools must list known tools");
  if (!(MCP_LEVELS as readonly unknown[]).includes(maxLevel)) return bad("maxLevel must be public or internal");
  await saveSettings(db(), guard.actor, { tools: MCP_TOOLS.filter((t) => tools.includes(t)), maxLevel: maxLevel as McpLevel });
  return NextResponse.json({ settings: await loadSettings(db()) });
}
