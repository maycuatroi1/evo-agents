import type { Db } from "../../db/client";
import { audit } from "../access/store";
import type { NodeDetail } from "./detail";

// A reader who meets a locked node may ask for the right to read it. The request is written to the audit log, where an
// admin of the space reads it; it grants nothing by itself.

export type RequestResult = { ok: true } | { ok: false; status: number; error: string };

export async function requestNodeAccess(db: Db, who: { login: string; name: string }, node: NodeDetail | null, reason: string): Promise<RequestResult> {
  if (!node) return { ok: false, status: 404, error: "no such node" };
  if (!node.locked) return { ok: false, status: 409, error: "you can already read this node" };
  await audit(db, {
    actor: { login: who.login, name: who.name },
    category: "access",
    action: "graph.node_access_requested",
    target: node.id,
    result: "warn",
    detail: { kind: node.kind, level: node.level, space: node.space, reason: reason.slice(0, 500) },
  });
  return { ok: true };
}
