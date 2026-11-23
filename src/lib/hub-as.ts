import { config } from "./config";
import type { HubCall } from "./dlp";
import { hubFetch } from "./hub";

/** The hub, called as the signed-in person whose session token this is. */
export function hubAs(token: string): HubCall {
  return (path, init) => hubFetch(config().hubUrl, token, path, init);
}
