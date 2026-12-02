import { z } from "zod";
import type { Translate } from "../i18n";
import { answerWith, type AnsweredBy, type ModelAsk } from "../model/answer";
import { answerText, type GraphView, type KgEvent } from "./explore";

// The Graph agent's answer, written by the model: after the kg tools read the neighbourhood of the question (the
// person's own hub session, so a node the person may not read never comes back), the Curator's task run of the space's
// hub project gets the question, what each kg call found and the nodes the person may see, and answers in words with
// the ids of the nodes it rests on. A locked node is never sent: only that some exist. The answer is checked before
// it is shown: the schema, and every cited id one of the nodes it was given. The rule reader (answerText) answers when
// the model cannot.

const MAX_TASK_NODES = 60;
const MAX_CITES = 8;

const ModelAnswer = z.object({
  answer: z.string().trim().min(1).max(2000),
  cites: z.array(z.string().min(1).max(300)).max(MAX_CITES).default([]),
});

/** The task the Curator's run gets: the question, the kg results and the visible nodes, and the answer's shape. */
export function graphTask(question: string, view: GraphView, events: KgEvent[], spaceNames: Map<string, string>): string {
  const visible = view.nodes.filter((n) => !n.locked).slice(0, MAX_TASK_NODES);
  const ids = new Set(visible.map((n) => n.id));
  const nodes = visible.map((n) => `- ${n.id} [${n.kind}] "${n.name}"${n.space ? ` in ${spaceNames.get(n.space) ?? n.space}` : ""}`).join("\n") || "(none)";
  const edges =
    view.edges
      .filter((e) => ids.has(e.src) && ids.has(e.dst))
      .slice(0, 120)
      .map((e) => `- ${e.src} -${e.rel}-> ${e.dst}`)
      .join("\n") || "(none)";
  const calls = events.filter((e) => e.tool !== "access.filter").map((e) => `- ${e.tool} ${e.summary}: ${e.result}${e.ok ? "" : " (failed)"}`).join("\n") || "(none)";
  return [
    "You are the Graph agent of a brand workspace's knowledge graph. Answer the person's question from the results of the",
    "knowledge-graph tools below only; say so when they do not hold the answer. Never guess beyond them.",
    "",
    "Question:",
    question.slice(0, 500),
    "",
    "Knowledge-graph calls:",
    calls,
    "Nodes found:",
    nodes,
    "Edges between them:",
    edges,
    view.withheld ? `${view.withheld} more nodes exist that the person may not read: say only that they exist.` : "",
    "",
    'Answer with one JSON object only: {"answer": "<two to four sentences, in the language of the question>", "cites":',
    `["<id of a node above the answer rests on>", ...]} with at most ${MAX_CITES} ids, the most relevant first.`,
  ].join("\n");
}

/** The model's answer with its cites, or null when it does not hold: an id that is not one of the visible nodes, or
 * no cite while the graph found something. */
export function checkGraphAnswer(json: unknown, view: GraphView): { answer: string; cites: string[] } | null {
  const parsed = ModelAnswer.safeParse(json);
  if (!parsed.success) return null;
  const visible = new Set(view.nodes.filter((n) => !n.locked).map((n) => n.id));
  const cites = [...new Set(parsed.data.cites)];
  if (cites.some((id) => !visible.has(id))) return null;
  if (visible.size && !cites.length) return null;
  return { answer: parsed.data.answer, cites };
}

export type GraphAsk = Omit<ModelAsk<{ answer: string; cites: string[] }>, "task" | "check" | "who" | "title">;

/** The answer in words and the nodes it cites: the model's when the space has a hub project and its answer holds, the
 * rule reader's otherwise, and who answered. */
export async function graphAnswer(
  question: string,
  view: GraphView,
  events: KgEvent[],
  t: Translate,
  spaceNames: Map<string, string>,
  ask: GraphAsk,
): Promise<{ answer: string; cites: string[]; by: AnsweredBy }> {
  const { value, by } = await answerWith(
    {
      ...ask,
      who: "curator",
      title: "Graph agent: an answer from the knowledge graph",
      task: graphTask(question, view, events, spaceNames),
      input: { surface: "graph", ...(ask.input ?? {}) },
      check: (json) => checkGraphAnswer(json, view),
    },
    () => ({ answer: answerText(view, t, spaceNames), cites: view.cites }),
  );
  return { ...value, by };
}
