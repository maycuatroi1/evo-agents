export type GraphDirection = "up" | "down" | "left" | "right";

export type NavigableNode = { key: string; row: number; x: number; width: number };

const centre = (node: NavigableNode) => node.x + node.width / 2;

export function neighbour(nodes: readonly NavigableNode[], from: string, direction: GraphDirection): string | null {
  const at = nodes.find((node) => node.key === from);
  if (!at) return null;
  if (direction === "left" || direction === "right") {
    const row = nodes.filter((node) => node.row === at.row).sort((a, b) => a.x - b.x);
    const next = row.indexOf(at) + (direction === "right" ? 1 : -1);
    return row[next]?.key ?? null;
  }
  const target = at.row + (direction === "down" ? 1 : -1);
  let best: NavigableNode | null = null;
  for (const node of nodes) {
    if (node.row !== target) continue;
    // The nearest centre; on a tie the one further left, so the move does not depend on the order of `nodes`.
    const distance = Math.abs(centre(node) - centre(at));
    const bestDistance = best ? Math.abs(centre(best) - centre(at)) : Infinity;
    if (distance < bestDistance || (distance === bestDistance && best && node.x < best.x)) best = node;
  }
  return best?.key ?? null;
}

export function arrowDirection(key: string): GraphDirection | null {
  switch (key) {
    case "ArrowUp":
      return "up";
    case "ArrowDown":
      return "down";
    case "ArrowLeft":
      return "left";
    case "ArrowRight":
      return "right";
    default:
      return null;
  }
}
