import type { RunTask } from "./run-tasks";

export type TaskRow = { task: RunTask; children: RunTask[] };

export type TaskLists = { agents: TaskRow[]; commands: RunTask[] };

export type TaskBoard = {
  running: TaskLists;
  finished: { agents: RunTask[]; commands: RunTask[] };
  agents: number;
  commands: number;
};

const lastEnded = (a: RunTask, b: RunTask) => (b.endedAt ?? "").localeCompare(a.endedAt ?? "") || b.seq - a.seq;

export function taskBoard(tasks: readonly RunTask[], active: boolean): TaskBoard {
  const running = (task: RunTask) => active && task.status === "running";
  const agentIds = new Set(tasks.filter((task) => task.kind === "agent").map((task) => task.id));
  const shown = (task: RunTask) => task.kind !== "command" || task.background || (task.parent !== null && agentIds.has(task.parent));
  const agents: TaskRow[] = [];
  const commands: RunTask[] = [];
  for (const task of tasks) {
    if (!running(task) || !shown(task)) continue;
    const owner = task.parent !== null ? tasks.find((other) => other.id === task.parent) : undefined;
    if (owner && (running(owner) || !task.background)) continue;
    if (task.kind === "agent") agents.push({ task, children: tasks.filter((child) => child.parent === task.id && running(child)) });
    else commands.push(task);
  }
  const ended = tasks.filter((task) => !running(task) && task.status !== "running" && (task.kind !== "command" || task.background));
  const children = agents.reduce((sum, row) => sum + row.children.length, 0);
  return {
    running: { agents, commands },
    finished: {
      agents: ended.filter((task) => task.kind === "agent").sort(lastEnded),
      commands: ended.filter((task) => task.kind !== "agent").sort(lastEnded),
    },
    agents: agents.length,
    commands: commands.length + children,
  };
}
