import type { Route } from "next";

import type { components } from "@/lib/api/schema";

type Schemas = components["schemas"];
export type Chat = Schemas["Chat"];
export type ChatSummary = Schemas["ChatSummary"];
export type ChatPage = Schemas["ChatPage"];
export type GroupMessage = Schemas["GroupMessage"];
export type ChatAuthor = Schemas["ChatAuthor"];
export type ChatAgent = Schemas["ChatAgent"];
export type ChatPerson = Schemas["ChatPerson"];
export type ChatMention = Schemas["ChatMention"];
export type ChatReaction = Schemas["ChatReaction"];
export type ChatEvent = Schemas["ChatEvent"];
export type ChatEvents = Schemas["ChatEvents"];
export type ChatProgress = Schemas["ChatProgress"];
export type ChatCreate = Schemas["ChatCreate"];
export type ChatCandidate = Schemas["ChatCandidate"];
export type ChatImageChange = Schemas["ChatImageChange"];
export type ChatLastMessage = Schemas["ChatLastMessage"];

export const MAX_TITLE_CHARS = 120;
export const MAX_MESSAGE_BYTES = 16 * 1024;
export const MAX_PEOPLE = 50;
export const MAX_AGENTS = 10;
export const MAX_EMOJI_KINDS = 20;
export const MAX_RUNS_PER_MESSAGE = 3;
export const LOGIN = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}$/;
export const ONE_LINE = /^[^\u0000-\u001f\u007f]+$/;

export { chatHref, chatsHref } from "@/lib/chat-keys";

export function chatRunHref(project: string, runId: number): Route {
  return `/p/${encodeURIComponent(project)}/runs/${runId}` as Route;
}

export function utf8Bytes(text: string): number {
  return new TextEncoder().encode(text).length;
}

export function noWorkerProject(refusal: string | null | undefined): string | null {
  const found = /has no worker that takes runs of project (\S+?),/.exec(refusal ?? "");
  return found ? found[1] : null;
}

// Mentions, as `chats.mention_names` reads them.

const FENCE = /^[ \t]*(`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^[ \t]*\1[ \t]*$|(?![\s\S]))/gm;
const SPAN = /(?<!`)(`+)(?!`)[\s\S]+?(?<!`)\1(?!`)/g;
const MENTION = /(?<![\p{L}\p{N}_@./-])@([A-Za-z0-9][A-Za-z0-9-]{0,99})/gu;
const MAX_MENTIONS = 20;

const blank = (match: string) => " ".repeat(match.length);

export function mentionNames(text: string): string[] {
  const plain = text.replace(FENCE, blank).replace(SPAN, blank);
  const names: string[] = [];
  for (const found of plain.matchAll(MENTION)) {
    const name = found[1].toLowerCase();
    if (!names.includes(name)) names.push(name);
    if (names.length === MAX_MENTIONS) break;
  }
  return names;
}

export type MentionQuery = { start: number; end: number; query: string };

const TYPING = /(?<![\p{L}\p{N}_@./-])@([A-Za-z0-9-]{0,100})$/u;

export function mentionAt(text: string, caret: number): MentionQuery | null {
  const found = TYPING.exec(text.slice(0, caret));
  if (!found) return null;
  return { start: caret - found[0].length, end: caret, query: found[1].toLowerCase() };
}

export function insertMention(text: string, at: MentionQuery, name: string): { text: string; caret: number } {
  const after = text.slice(at.end);
  const glue = after.startsWith(" ") ? "" : " ";
  const inserted = `@${name}${glue}`;
  return { text: text.slice(0, at.start) + inserted + after, caret: at.start + inserted.length + (glue ? 0 : 1) };
}

const SKILL_TYPING = /(?<![^\s])\/([A-Za-z0-9:_-]{0,100})$/u;

export function skillAt(text: string, caret: number): MentionQuery | null {
  const found = SKILL_TYPING.exec(text.slice(0, caret));
  if (!found) return null;
  return { start: caret - found[0].length, end: caret, query: found[1].toLowerCase() };
}

export function insertSkill(text: string, at: MentionQuery, name: string): { text: string; caret: number } {
  const after = text.slice(at.end);
  const glue = after.startsWith(" ") ? "" : " ";
  const inserted = `/${name}${glue}`;
  return { text: text.slice(0, at.start) + inserted + after, caret: at.start + inserted.length + (glue ? 0 : 1) };
}

export type SkillTarget = { name: string; description: string; project: string | null };

export function skillTargets(skills: readonly SkillTarget[], chat: Pick<Chat, "agents">): SkillTarget[] {
  const projects = new Set(chat.agents.filter((agent) => !agent.deleted).map((agent) => agent.project));
  const seen = new Set<string>();
  return skills
    .filter((skill) => skill.project === null || projects.has(skill.project))
    .sort((a, b) => Number(a.project === null) - Number(b.project === null) || a.name.localeCompare(b.name))
    .filter((skill) => !seen.has(skill.name) && Boolean(seen.add(skill.name)));
}

export function suggestSkills(skills: readonly SkillTarget[], query: string, limit = 8): SkillTarget[] {
  const wanted = query.toLowerCase();
  const score = (skill: SkillTarget) => {
    const name = skill.name.toLowerCase();
    if (name.startsWith(wanted)) return 0;
    if (name.split(/[:_-]/).some((word) => word.startsWith(wanted))) return 1;
    if (name.includes(wanted) || skill.description.toLowerCase().includes(wanted)) return 2;
    return null;
  };
  return skills
    .map((skill, index) => ({ skill, index, rank: score(skill) }))
    .filter((item): item is { skill: SkillTarget; index: number; rank: number } => item.rank !== null)
    .sort((a, b) => a.rank - b.rank || a.index - b.index)
    .slice(0, limit)
    .map((item) => item.skill);
}

export type MentionTarget =
  | { kind: "agent"; name: string; label: string; agent: ChatAgent }
  | { kind: "project"; name: string; label: string; agent: ChatAgent }
  | { kind: "person"; name: string; label: string; avatarUrl: string | null };

export function mentionTargets(chat: Pick<Chat, "agents" | "people">, me: string | null): MentionTarget[] {
  const agents = chat.agents.filter((agent) => !agent.deleted);
  const named = agents
    .filter((agent) => !agent.is_default)
    .sort((a, b) => a.handle.localeCompare(b.handle))
    .map((agent): MentionTarget => ({ kind: "agent", name: agent.handle, label: agent.name, agent }));
  const projects = agents
    .filter((agent) => agent.is_default)
    .sort((a, b) => a.handle.localeCompare(b.handle))
    .map((agent): MentionTarget => ({ kind: "project", name: agent.handle, label: agent.project, agent }));
  const people = chat.people
    .filter((person) => person.login.toLowerCase() !== me?.toLowerCase())
    .sort((a, b) => a.login.localeCompare(b.login))
    .map((person): MentionTarget => ({ kind: "person", name: person.login, label: person.login, avatarUrl: person.avatar_url }));
  return [...named, ...projects, ...people];
}

export function suggestTargets(targets: readonly MentionTarget[], query: string, limit = 8): MentionTarget[] {
  const wanted = query.toLowerCase();
  const score = (target: MentionTarget) => {
    const name = target.name.toLowerCase();
    const label = target.label.toLowerCase();
    if (name.startsWith(wanted)) return 0;
    if (label.startsWith(wanted) || label.split(/\s+/).some((word) => word.startsWith(wanted))) return 1;
    if (name.includes(wanted) || label.includes(wanted)) return 2;
    return null;
  };
  return targets
    .map((target, index) => ({ target, index, rank: score(target) }))
    .filter((item): item is { target: MentionTarget; index: number; rank: number } => item.rank !== null)
    .sort((a, b) => a.rank - b.rank || a.index - b.index)
    .slice(0, limit)
    .map((item) => item.target);
}

export function handedAgents(text: string, chat: Pick<Chat, "agents">): ChatAgent[] {
  const agents = new Map(chat.agents.filter((agent) => !agent.deleted).map((agent) => [agent.handle, agent]));
  return mentionNames(text).flatMap((name) => {
    const agent = agents.get(name);
    return agent ? [agent] : [];
  });
}

export type PullLink = { url: string; repo: string; number: number };

const PULL = /https:\/\/github\.com\/([A-Za-z0-9-]+\/[A-Za-z0-9._-]+)\/pull\/([0-9]+)/g;

export function pullLinks(body: string): PullLink[] {
  const seen = new Set<string>();
  const links: PullLink[] = [];
  for (const found of body.matchAll(PULL)) {
    const url = found[0];
    if (seen.has(url)) continue;
    seen.add(url);
    links.push({ url, repo: found[1], number: Number(found[2]) });
  }
  return links;
}

export function unreadTotal(chats: readonly Pick<ChatSummary, "unread">[]): number {
  return chats.reduce((sum, chat) => sum + chat.unread, 0);
}

export function filterChats<T extends Pick<ChatSummary, "title" | "people" | "agents"> & Partial<Pick<ChatSummary, "direct_agent">>>(
  chats: readonly T[],
  query: string,
): T[] {
  const wanted = query.trim().toLowerCase().replace(/^@/, "");
  if (!wanted) return [...chats];
  return chats.filter(
    (chat) =>
      chat.title.toLowerCase().includes(wanted) ||
      !!chat.direct_agent?.name.toLowerCase().includes(wanted) ||
      chat.people.some((login) => login.toLowerCase().includes(wanted)) ||
      chat.agents.some((handle) => handle.includes(wanted)),
  );
}

export function chatName(chat: Pick<ChatSummary, "title" | "kind"> & { direct_agent?: Pick<ChatAuthor, "name"> | null }): string {
  return (chat.kind === "direct" ? chat.direct_agent?.name : undefined) ?? chat.title;
}

export type ChatFace =
  | { kind: "agent"; agent: ChatAuthor }
  | { kind: "image"; url: string; faces: ChatAuthor[] }
  | { kind: "members"; faces: ChatAuthor[] }
  | { kind: "none" };

export const FACES_SHOWN = 2;

function groupFace(imageUrl: string | null, faces: readonly ChatAuthor[]): ChatFace {
  const shown = faces.slice(0, FACES_SHOWN);
  if (imageUrl) return { kind: "image", url: imageUrl, faces: shown };
  return shown.length ? { kind: "members", faces: shown } : { kind: "none" };
}

export function summaryFace(chat: Pick<ChatSummary, "kind" | "image_url" | "direct_agent" | "faces">): ChatFace {
  if (chat.kind === "direct" && chat.direct_agent) return { kind: "agent", agent: chat.direct_agent };
  return groupFace(chat.image_url, chat.faces);
}

export function agentAuthor(agent: ChatAgent): ChatAuthor {
  const { handle, project, name, color, icon_url, deleted } = agent;
  return { kind: "agent", handle, project, name, color, icon_url, deleted };
}

export function personAuthor(person: Pick<ChatPerson, "login" | "avatar_url">): ChatAuthor {
  return { kind: "person", login: person.login, name: person.login, deleted: false, avatar_url: person.avatar_url };
}

export function chatFace(chat: Pick<Chat, "kind" | "image_url" | "agents" | "people">, me: string | null): ChatFace {
  if (chat.kind === "direct" && chat.agents[0]) return { kind: "agent", agent: agentAuthor(chat.agents[0]) };
  const others = [
    ...chat.agents.map((agent) => ({ at: agent.added_at, author: agentAuthor(agent) })),
    ...chat.people
      .filter((person) => person.login.toLowerCase() !== me?.toLowerCase())
      .map((person) => ({ at: person.added_at, author: personAuthor(person) })),
  ].sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  return groupFace(chat.image_url, others.map((other) => other.author));
}

export function isMine(author: Pick<ChatAuthor, "kind" | "login">, me: string | null): boolean {
  return author.kind === "person" && !!me && author.login?.toLowerCase() === me.toLowerCase();
}

export type ListTime = "time" | "weekday" | "date" | "year";

function dayOf(date: Date, timeZone: string): { key: string; utc: number; year: string } {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(date);
  const part = (type: string) => parts.find((item) => item.type === type)?.value ?? "";
  const key = `${part("year")}-${part("month")}-${part("day")}`;
  return { key, utc: Date.parse(`${key}T00:00:00Z`), year: part("year") };
}

export function listTime(when: Date, now: Date, timeZone: string): ListTime {
  const day = dayOf(when, timeZone);
  const today = dayOf(now, timeZone);
  if (day.key === today.key) return "time";
  const days = Math.round((today.utc - day.utc) / 86_400_000);
  if (days > 0 && days < 7) return "weekday";
  return day.year === today.year ? "date" : "year";
}

export function titleProblem(title: string): "blank" | "long" | "line" | null {
  if (!title.trim()) return "blank";
  if ([...title].length > MAX_TITLE_CHARS) return "long";
  return ONE_LINE.test(title) ? null : "line";
}
