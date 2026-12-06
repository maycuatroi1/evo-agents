export const INSTALL_COMMAND = "uv tool install 'evo-ak[graphify,worker]'";

export function hubLoginCommand(hubUrl: string): string {
  return `evo-agents hub login --url ${hubUrl}`;
}
