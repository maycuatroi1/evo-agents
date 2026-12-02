/**
 * The links a page in a sandboxed frame may ask the web to open in a new tab: `openLink` of the bridges evo-answer/1
 * (components/chats/answer-bridge.ts) and evo-plugin/1 (components/plugins/bridge.ts). Such a frame has no
 * allow-popups, so a link of its own with target _blank opens nothing; the web opens it instead, only over https.
 */

export const MAX_LINK_CHARS = 2048;

/**
 * `value` as an absolute https URL, normalised; null for any other scheme, a relative or malformed URL, one with
 * credentials, whitespace or control characters, or one longer than MAX_LINK_CHARS.
 */
export function httpsLink(value: unknown): string | null {
  if (typeof value !== "string" || value.length > MAX_LINK_CHARS || /[\u0000-\u001f\u007f\s]/.test(value)) return null;
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return null;
  }
  if (url.protocol !== "https:" || !url.hostname || url.username || url.password) return null;
  return url.href;
}
