export const DEFAULT_LIMIT = 150;
export const LIMITS = [50, 150, 300, 600, 1000] as const;
export const DEPTHS = [1, 2, 3] as const;
export type Depth = (typeof DEPTHS)[number];
export const EXPAND_LIMIT = 40;

export function parseLimit(value: string | null | undefined): number {
  const found = Number(value);
  return LIMITS.includes(found as (typeof LIMITS)[number]) ? found : DEFAULT_LIMIT;
}

export function parseDepth(value: string | null | undefined): Depth {
  const found = Number(value);
  return found === 2 || found === 3 ? found : 1;
}
