import { NextResponse } from "next/server";
import { HubError } from "../hub";
import { FlowError } from "./graph";

/** A Flow route's error as JSON: the graph's own refusals with their status, the hub's as 502; anything else is
 * thrown on, to the framework's 500. */
export function flowError(x: unknown): NextResponse {
  if (x instanceof FlowError) return NextResponse.json({ error: x.message }, { status: x.status });
  if (x instanceof HubError) return NextResponse.json({ error: x.message }, { status: 502 });
  throw x;
}
