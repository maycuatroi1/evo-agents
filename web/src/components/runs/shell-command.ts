function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function unwrapShell(command: string): string {
  const match = /^\s*(?:\/(?:usr\/)?bin\/)?(?:ba|z)?sh\s+-l?c\s+(['"])([\s\S]*)\1\s*$/.exec(command);
  return match ? match[2] : command;
}

const SETUP =
  /^\s*(?:cd\s+(?:"[^"]*"|'[^']*'|[^\s;&|]+)|export\s+[^&;|]+?|(?:source|\.)\s+[^\s;&|]+|set\s+[-+][A-Za-z]+|[A-Za-z_][A-Za-z0-9_]*=(?:"[^"]*"|'[^']*'|[^\s;&|]*)(?:\s+[A-Za-z_][A-Za-z0-9_]*=(?:"[^"]*"|'[^']*'|[^\s;&|]*))*)\s*(?:&&|;)\s*/;

export function commandGist(command: string): string {
  let rest = command;
  for (let match = SETUP.exec(rest); match && match[0].length < rest.length; match = SETUP.exec(rest)) {
    rest = rest.slice(match[0].length);
  }
  return rest === command ? command : rest.trim() || command;
}

const SHORT_COMMAND = 48;

export function commandInput(input: unknown): string | null {
  if (!isRecord(input)) return null;
  const value = input.command ?? input.cmd;
  const raw = typeof value === "string" ? value : Array.isArray(value) && value.every((item) => typeof item === "string") ? value.join(" ") : null;
  const command = raw ? unwrapShell(raw).trim() : "";
  if (!command) return null;
  return command.includes("\n") || command.length >= SHORT_COMMAND || commandGist(command) !== command ? command : null;
}

export function worktreePath(path: string): string {
  const match = /\/worktrees\/[^/]+\/[^/]+\/(.+)$/.exec(path);
  return match ? match[1] : path;
}
