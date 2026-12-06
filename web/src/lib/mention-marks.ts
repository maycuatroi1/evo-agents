export type MentionMark = {
  name: string;
  label: string;
  kind: "agent" | "person";
  bare: boolean;
};

export type MentionPiece = string | MentionMark;

const NAME_CHAR = String.raw`[\p{L}\p{N}_@./-]`;
const AT = String.raw`@([A-Za-z0-9][A-Za-z0-9-]{0,99})`;
const SPECIAL = /[.*+?^${}()|[\]\\]/g;
// A login this short is a word too ("an", "bao"): it is marked after `@` only.
const MIN_BARE = 4;

export function chatMentionMarks(chat: {
  agents: readonly { handle: string; name: string }[];
  people: readonly { login: string }[];
}): MentionMark[] {
  return [
    ...chat.agents.map((agent): MentionMark => ({ name: agent.handle, label: agent.name || agent.handle, kind: "agent", bare: false })),
    ...chat.people.map((person): MentionMark => ({ name: person.login, label: person.login, kind: "person", bare: person.login.length >= MIN_BARE })),
  ];
}

function pattern(marks: readonly MentionMark[]): RegExp {
  const bare = marks
    .filter((mark) => mark.bare)
    .map((mark) => mark.name.replace(SPECIAL, "\\$&"))
    .sort((a, b) => b.length - a.length);
  const words = bare.length ? [String.raw`(${bare.join("|")})(?![\p{L}\p{N}_/-]|\.[\p{L}\p{N}])`] : [];
  return new RegExp(`(?<!${NAME_CHAR})(?:${[AT, ...words].join("|")})`, "giu");
}

export function splitMentions(text: string, marks: readonly MentionMark[]): MentionPiece[] {
  if (!marks.length || !text) return text ? [text] : [];
  const byName = new Map(marks.map((mark) => [mark.name.toLowerCase(), mark]));
  const pieces: MentionPiece[] = [];
  let last = 0;
  for (const found of text.matchAll(pattern(marks))) {
    const name = (found[1] ?? found[2]).toLowerCase();
    const mark = byName.get(name);
    if (!mark || (found[1] === undefined && !mark.bare)) continue;
    if (found.index > last) pieces.push(text.slice(last, found.index));
    pieces.push(mark);
    last = found.index + found[0].length;
  }
  if (last < text.length) pieces.push(text.slice(last));
  return pieces;
}

export function summaryMentionMarks(chat: { agents: readonly string[]; people: readonly string[] }): MentionMark[] {
  return [
    ...chat.agents.map((handle): MentionMark => ({ name: handle, label: handle, kind: "agent", bare: false })),
    ...chat.people.map((login): MentionMark => ({ name: login, label: login, kind: "person", bare: false })),
  ];
}

export function plainMentions(text: string, marks: readonly MentionMark[]): string {
  return splitMentions(text, marks)
    .map((piece) => (typeof piece === "string" ? piece : piece.label))
    .join("");
}

type MdNode = { type: string; value?: string; children?: MdNode[]; data?: Record<string, unknown> };

// Where a name is not a mention: code, a link's or an image's text, raw HTML (shown as text).
const LEFT = new Set(["code", "inlineCode", "link", "linkReference", "image", "imageReference", "html", "definition"]);

// A value of a chat message the hub kept as the sender's secret, named in its place (evo_agents/hub/chat_secrets.py).
const SECRET_REFERENCE = /\[secret:(chat-[0-9]+-[0-9]+-[0-9]+)\]/g;

export function splitSecrets(text: string): (string | { secret: string })[] {
  const pieces: (string | { secret: string })[] = [];
  let last = 0;
  for (const found of text.matchAll(SECRET_REFERENCE)) {
    if (found.index > last) pieces.push(text.slice(last, found.index));
    pieces.push({ secret: found[1] });
    last = found.index + found[0].length;
  }
  if (last < text.length) pieces.push(text.slice(last));
  return pieces;
}

function secretNodes(text: string): MdNode[] {
  return splitSecrets(text).map((piece) =>
    typeof piece === "string"
      ? { type: "text", value: piece }
      : {
          type: "secretReference",
          data: { hName: "span", hProperties: { dataSecret: piece.secret }, hChildren: [{ type: "text", value: piece.secret }] },
        },
  );
}

export function remarkMentions(marks: readonly MentionMark[]) {
  const walk = (node: MdNode) => {
    if (!node.children || LEFT.has(node.type)) return;
    node.children = node.children.flatMap((child): MdNode[] => {
      if (child.type !== "text") {
        walk(child);
        return [child];
      }
      const pieces = splitMentions(child.value ?? "", marks);
      if (pieces.length === 1 && typeof pieces[0] === "string" && !pieces[0].includes("[secret:")) return [child];
      return pieces.flatMap((piece): MdNode | MdNode[] =>
        typeof piece === "string"
          ? secretNodes(piece)
          : {
              type: "mention",
              data: {
                hName: "span",
                hProperties: { dataMention: piece.name.toLowerCase(), dataKind: piece.kind },
                hChildren: [{ type: "text", value: piece.label }],
              },
            },
      );
    });
  };
  return (tree: MdNode) => walk(tree);
}
