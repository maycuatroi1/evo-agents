export type Ran = {
  model?: string | null;
  model_used?: string | null;
  effort_used?: string | null;
  spend?: { models: { model: string; tokens: { total: number } }[] } | null;
};

const FAMILY_FIRST = /^claude-([a-z]+)-(\d{1,2})(?:-(\d{1,2}))?(?:-\d{8})?$/;
const VERSION_FIRST = /^claude-(\d{1,2})(?:-(\d{1,2}))?-([a-z]+)(?:-\d{8})?$/;
const LONG_CONTEXT = /\[1m\]$/i;

export function modelName(model: string): string {
  const id = model.replace(LONG_CONTEXT, "").toLowerCase();
  const long = LONG_CONTEXT.test(model) ? " 1M" : "";
  const newer = FAMILY_FIRST.exec(id);
  const older = newer ? null : VERSION_FIRST.exec(id);
  const [family, major, minor] = newer ? newer.slice(1) : older ? [older[3], older[1], older[2]] : [];
  if (!family || !major) return model;
  return `${family[0]?.toUpperCase()}${family.slice(1)} ${minor ? `${major}.${minor}` : major}${long}`;
}

export function modelOf(run: Ran): string | null {
  const said = run.model_used || run.model || null;
  const alias = said?.replace(LONG_CONTEXT, "").toLowerCase() ?? "";
  if (/\d/.test(alias)) return said;
  const spent = (run.spend?.models ?? []).filter((entry) => entry.model && entry.model.toLowerCase().includes(alias));
  const main = spent.reduce<(typeof spent)[number] | null>((top, entry) => (top && top.tokens.total >= entry.tokens.total ? top : entry), null);
  return main?.model ?? said;
}
