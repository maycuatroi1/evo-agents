import { type Tone, type ToolKind, toolLabel, type ToolStatus, type TraceItem } from "@/components/runs/trace-model";

export const DIGEST_ITEMS = 5;
export const DIGEST_CHARS = 160;

type Line = { key: string; at: string };
export type DigestLine =
  | (Line & { type: "agent"; text: string; thoughtMs: number | null })
  | (Line & { type: "tool"; kind: ToolKind; name: string | null; arg: string | null; status: ToolStatus; failed: boolean; exitCode: number | null; ms: number | null })
  | (Line & { type: "plan"; done: number; total: number })
  | (Line & { type: "user"; from: string | null; text: string; decisionId: number | null })
  | (Line & { type: "system"; text: string; tone: Tone })
  | (Line & { type: "ask"; question: string; decisionId: number });

export function plainText(markdown: string): string {
  return markdown
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/^[ \t]{0,3}(?:#{1,6}[ \t]+|>[ \t]?|[-*+][ \t]+(?:\[[ xX]\][ \t]+)?|\d+[.)][ \t]+)/gm, "")
    .replace(/(\*\*|`+|~~)/g, "")
    .replace(/(^|[\s(])\*(\S(?:.*?\S)?)\*(?=[\s).,;:!?]|$)/g, "$1$2");
}

export function oneLine(text: string, max = DIGEST_CHARS): string {
  const flat = text.replace(/\s+/g, " ").trim();
  if (flat.length <= max) return flat;
  return `${flat.slice(0, max - 1).trimEnd()}…`;
}

function line(item: TraceItem): DigestLine | null {
  const base = { key: item.key, at: item.at };
  switch (item.type) {
    case "agent": {
      const text = oneLine(plainText(item.text));
      if (!text && !item.thought) return null;
      return { ...base, type: "agent", text, thoughtMs: text ? null : (item.thought?.ms ?? null) };
    }
    case "tool": {
      const { tool } = item;
      const { name, arg } = toolLabel(tool);
      return {
        ...base,
        type: "tool",
        kind: tool.kind,
        name,
        arg: arg === null ? null : oneLine(arg),
        status: tool.status,
        failed: tool.status === "failed" || (tool.exitCode !== null && tool.exitCode !== 0),
        exitCode: tool.exitCode,
        ms: tool.ms,
      };
    }
    case "plan":
      return { ...base, type: "plan", done: item.entries.filter((entry) => entry.status === "completed").length, total: item.entries.length };
    case "user":
      return { ...base, type: "user", from: item.from, text: oneLine(item.text), decisionId: item.decisionId };
    case "system":
      return { ...base, type: "system", text: oneLine(item.text), tone: item.tone };
    case "ask":
      return { ...base, type: "ask", question: oneLine(item.question), decisionId: item.decisionId };
    case "move":
    case "raw":
      return null;
  }
}

export function agentDigest(items: readonly TraceItem[], decisionId: number, count = DIGEST_ITEMS): DigestLine[] {
  const lines: DigestLine[] = [];
  for (let index = items.length - 1; index >= 0 && lines.length < count; index -= 1) {
    const item = items[index];
    if (item.type === "ask" && item.decisionId === decisionId) continue;
    const found = line(item);
    if (found) lines.push(found);
  }
  return lines.reverse();
}
