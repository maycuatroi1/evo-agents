import { PROJECT_NAME } from "@/lib/queries";

export const INSTALL_COMMAND = "uv tool install 'evo-ak[graphify,worker]'";

export const SERVICE_COMMAND = "evo-agents worker service install";

export const REGISTER_COMMAND = "evo-agents hub project register";

const MARKETPLACE = "https://github.com/maycuatroi1/evo-agents";

export const CLAUDE_PLUGIN_COMMANDS = [
  `claude plugin marketplace add ${MARKETPLACE}`,
  "claude plugin install evo-hub@evo-agents",
  "claude plugin install evo-kg@evo-agents",
] as const;

export const CODEX_PLUGIN_COMMANDS = [`codex plugin marketplace add ${MARKETPLACE}`, "codex plugin add evo-hub@evo-agents"] as const;

export function hubLoginCommand(hubUrl: string): string {
  return `evo-agents hub login --url ${hubUrl}`;
}

export function harnessInitCommand(project: string): string {
  const name = project.trim();
  return PROJECT_NAME.test(name) ? `evo-agents harness init --project ${name}` : "evo-agents harness init";
}
