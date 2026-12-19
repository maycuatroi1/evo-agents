export const SLUG = /^[a-z0-9][a-z0-9-]{0,99}$/;

export function versionParam(value: string | string[] | undefined): number | null {
  const text = Array.isArray(value) ? value[0] : value;
  if (!text || !/^[1-9][0-9]{0,8}$/.test(text)) return null;
  return Number(text);
}
