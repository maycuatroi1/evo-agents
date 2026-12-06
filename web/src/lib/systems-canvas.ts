export type Line = { id: string; source: string; target: string };

export type Pointer = { node: string } | { line: string } | null;

export type Focus = { nodes: ReadonlySet<string>; lines: ReadonlySet<string> };

export const BEND_STEP = 28;

export function bendsOf(lines: readonly Line[]): Map<string, number> {
  const pairs = new Map<string, Line[]>();
  for (const line of lines) {
    const key = [line.source, line.target].sort().join("\u0000");
    pairs.set(key, [...(pairs.get(key) ?? []), line]);
  }
  const bends = new Map<string, number>();
  for (const group of pairs.values()) {
    const first = [group[0].source, group[0].target].sort()[0];
    group.forEach((line, index) => {
      const offset = (index - (group.length - 1) / 2) * BEND_STEP;
      // A line's left turns over with its direction: measure every offset along the pair's one direction.
      bends.set(line.id, offset === 0 ? 0 : line.source === first ? offset : -offset);
    });
  }
  return bends;
}

export function focusOf(lines: readonly Line[], pointer: Pointer): Focus | null {
  if (!pointer) return null;
  if ("line" in pointer) {
    const line = lines.find((each) => each.id === pointer.line);
    return line ? { nodes: new Set([line.source, line.target]), lines: new Set([line.id]) } : null;
  }
  const touching = lines.filter((line) => line.source === pointer.node || line.target === pointer.node);
  return { nodes: new Set([pointer.node, ...touching.flatMap((line) => [line.source, line.target])]), lines: new Set(touching.map((line) => line.id)) };
}
