export const REPO_URL = "https://github.com/maycuatroi1/evo-agents";

export type DocLink = { file: string; anchor?: string };

export function docHref({ file, anchor }: DocLink): string {
  return `${REPO_URL}/blob/main/${file}${anchor ? `#${anchor}` : ""}`;
}

export const README: DocLink = { file: "README.md", anchor: "evo-agents" };
export const ROADMAP: DocLink = { file: "docs/roadmap.md" };
export const LICENSE: DocLink = { file: "LICENSE" };

export const INVITE_FORM_URL = `${REPO_URL}/issues/new?template=invite.yml`;

export const GETTING_STARTED: DocLink = { file: "docs/getting-started.md", anchor: "run-your-first-plan" };
export const LOCAL_GRAPH: DocLink = { file: "docs/getting-started.md", anchor: "build-a-project-knowledge-base" };
