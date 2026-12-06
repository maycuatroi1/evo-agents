export function invitePath(token: string): string {
  return `/invite/${encodeURIComponent(token)}`;
}
