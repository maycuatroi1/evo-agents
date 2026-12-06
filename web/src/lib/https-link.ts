export const MAX_LINK_CHARS = 2048;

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
