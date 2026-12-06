import { userAgentFromString } from "next/server";

export function mobileHint(headers: Pick<Headers, "get">): boolean {
  if (headers.get("sec-ch-ua-mobile") === "?1") return true;
  return userAgentFromString(headers.get("user-agent") ?? undefined).device.type === "mobile";
}
