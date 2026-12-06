export const START = /^([ \t]*)step:[ \t]*\S/;
const RESULT = /^[ \t]*result:[ \t]*(pass|fail)\b/i;

export const linesOf = (text: string): string[] => text.replace(/\r\n?/g, "\n").split("\n");

export function reportStart(lines: string[]): number {
  return lines.findIndex((line, index) => START.test(line) && RESULT.test(lines[index + 1] ?? ""));
}

export const holdsStepReport = (text: string): boolean => reportStart(linesOf(text)) >= 0;
