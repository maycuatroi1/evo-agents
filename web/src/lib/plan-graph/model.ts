import type { PlanStep } from "@/lib/plans";

export type DependencyKind = "drawn" | "implied" | "unknown" | "cycle";

export type Dependency = {
  from: string;
  to: string;
  fromIndex: number | null;
  toIndex: number;
  kind: DependencyKind;
  fromDone: boolean;
};

export type StepRelations = {
  ready: boolean;
  waitingOn: string[];
  ancestors: string[];
  descendants: string[];
};

export type DependencyGraph = {
  dependencies: Dependency[];
  relations: StepRelations[];
  parents: number[][];
};

export function keyIndex(steps: readonly PlanStep[]): Map<string, number> {
  const found = new Map<string, number>();
  steps.forEach((step, position) => {
    if (!found.has(step.key)) found.set(step.key, position);
  });
  return found;
}

function reach(start: number, next: readonly number[][]): Set<number> {
  const seen = new Set<number>();
  const stack = [...next[start]];
  while (stack.length) {
    const at = stack.pop() as number;
    if (seen.has(at)) continue;
    seen.add(at);
    stack.push(...next[at]);
  }
  return seen;
}

function asKeys(steps: readonly PlanStep[], positions: Set<number>): string[] {
  return [...positions].filter((p) => p >= 0).sort((a, b) => a - b).map((p) => steps[p].key);
}

export function dependencyGraph(steps: readonly PlanStep[]): DependencyGraph {
  const byKey = keyIndex(steps);
  // depends_on per step, each key once and in its order, resolved to a position (-1 for a key no step has).
  const declared = steps.map((step) => [...new Set(step.dependsOn)].map((key) => ({ key, at: byKey.get(key) ?? -1 })));

  const cycle = steps.map(() => new Set<string>());
  const state = steps.map(() => 0); // 0 not seen, 1 on the walk, 2 finished
  for (let root = 0; root < steps.length; root += 1) {
    if (state[root] !== 0) continue;
    const walk: { at: number; next: number }[] = [{ at: root, next: 0 }];
    state[root] = 1;
    while (walk.length) {
      const frame = walk[walk.length - 1];
      const entry = declared[frame.at][frame.next];
      if (!entry) {
        state[frame.at] = 2;
        walk.pop();
        continue;
      }
      frame.next += 1;
      if (entry.at < 0) continue;
      if (state[entry.at] === 1) cycle[frame.at].add(entry.key);
      else if (state[entry.at] === 0) {
        state[entry.at] = 1;
        walk.push({ at: entry.at, next: 0 });
      }
    }
  }

  // What each step waits for along the entries that close no cycle: the plan's shape as a DAG.
  const acyclic = declared.map((entries, at) =>
    entries.filter((entry) => entry.at >= 0 && !cycle[at].has(entry.key)).map((entry) => entry.at),
  );
  const above = acyclic.map((_, at) => reach(at, acyclic));

  const dependencies: Dependency[] = [];
  const parents: number[][] = steps.map(() => []);
  declared.forEach((entries, at) => {
    const direct = acyclic[at];
    for (const entry of entries) {
      let kind: DependencyKind;
      if (entry.at < 0) kind = "unknown";
      else if (cycle[at].has(entry.key)) kind = "cycle";
      else if (direct.some((other) => other !== entry.at && above[other].has(entry.at))) kind = "implied";
      else kind = "drawn";
      if (kind === "drawn") parents[at].push(entry.at);
      dependencies.push({
        from: entry.key,
        to: steps[at].key,
        fromIndex: entry.at < 0 ? null : steps[entry.at].index,
        toIndex: steps[at].index,
        kind,
        fromDone: entry.at >= 0 && steps[entry.at].group === "done",
      });
    }
  });

  const up = declared.map((entries) => entries.filter((entry) => entry.at >= 0).map((entry) => entry.at));
  const down: number[][] = steps.map(() => []);
  up.forEach((targets, at) => targets.forEach((target) => down[target].push(at)));

  const relations = steps.map((step, at): StepRelations => {
    const known = declared[at].filter((entry) => entry.at >= 0);
    const waitingOn = known.filter((entry) => steps[entry.at].group !== "done").map((entry) => entry.key);
    const ancestors = reach(at, up);
    const descendants = reach(at, down);
    ancestors.delete(at);
    descendants.delete(at);
    return {
      ready: step.group === "pending" && waitingOn.length === 0,
      waitingOn,
      ancestors: asKeys(steps, ancestors),
      descendants: asKeys(steps, descendants),
    };
  });

  return { dependencies, relations, parents };
}
