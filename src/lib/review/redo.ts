// A request for changes at any level of the sign-off sends the work back to the crew: the crew's final approval, when
// it waits, is answered with `redo`, the note and the open pins of the live versions. The tasks redone are the ones
// that made the formats with an open pin; with no pin, or none on a format a task makes, every task that makes a
// deliverable. The runtime resets what depends on them, and hands the note to each agent redoing a task.

export interface RedoTask {
  key: string;
  /** The deliverable format the task makes, when it makes one. */
  format?: string | null;
}

export interface OpenPin {
  format: string;
  version: number;
  body: string;
}

/** The task that writes the copy makes the text formats. */
const COPY_TASK = "copy";
const TEXT_FORMATS = new Set(["pr", "copy", "text"]);
const MAX_NOTE = 2000;

/** Which tasks to do again for a request for changes, in the plan's order. */
export function redoTasks(tasks: RedoTask[], pins: OpenPin[]): string[] {
  const makers = tasks.filter((t) => t.format || t.key === COPY_TASK);
  const pinned = new Set(pins.map((p) => p.format));
  const hit = makers.filter((t) => (t.format ? pinned.has(t.format) : [...pinned].some((f) => TEXT_FORMATS.has(f))));
  const chosen = hit.length ? hit : makers;
  // A plan with no task that makes a deliverable (the IMC plan) redoes its last task.
  if (!chosen.length) return tasks.length ? [tasks[tasks.length - 1]!.key] : [];
  return chosen.map((t) => t.key);
}

/** The note the crew gets: who asked at which level, why, and each open pin. Cut to what the approval answer takes. */
export function redoNote(input: { level: string; by: string; note: string; pins: OpenPin[] }): string {
  const head = `${input.level} (${input.by}) asked for changes: ${input.note.trim()}`;
  const pins = input.pins.map((p) => `- ${p.format} v${p.version}: ${p.body.replace(/\s+/g, " ").trim()}`);
  const text = pins.length ? `${head}\nOpen pins:\n${pins.join("\n")}` : head;
  return text.length > MAX_NOTE ? `${text.slice(0, MAX_NOTE - 1)}…` : text;
}

/** The answer to the crew's final approval that sends the work back. */
export function redoAnswer(tasks: RedoTask[], input: { level: string; by: string; note: string; pins: OpenPin[] }) {
  return { approved: false as const, redo: redoTasks(tasks, input.pins), note: redoNote(input) };
}
