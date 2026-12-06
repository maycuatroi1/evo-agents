import { isObject, type PlanStep, text } from "@/lib/plans";

export type StepCriterion = {
  id: string | null;
  text: string | null;
};

export function planCriteria(acceptance: unknown): Map<string, string> {
  const found = new Map<string, string>();
  if (!Array.isArray(acceptance)) return found;
  for (const item of acceptance) {
    if (!isObject(item)) continue;
    const id = text(item.id);
    const words = text(item.criterion) ?? text(item.what);
    if (id !== null && words !== null && !found.has(id)) found.set(id, words.trim());
  }
  return found;
}

export function stepCriteria(step: Pick<PlanStep, "extra">, criteria: ReadonlyMap<string, string>): StepCriterion[] {
  const listed = step.extra.find(([key]) => key === "acceptance")?.[1];
  const items = Array.isArray(listed) ? listed : listed === undefined ? [] : [listed];
  return items
    .map(text)
    .filter((item): item is string => item !== null && item.trim() !== "")
    .map((item) => {
      const id = item.trim();
      if (criteria.has(id)) return { id, text: criteria.get(id) ?? null };
      // A short token with no space reads as an id the plan lacks; anything longer is a sentence of the step's own.
      return /^\S{1,24}$/.test(id) ? { id, text: null } : { id: null, text: item.trim() };
    });
}
