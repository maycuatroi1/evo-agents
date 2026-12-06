export const ADD_OPEN = "\u2E02";
export const ADD_CLOSE = "\u2E03";
export const DEL_OPEN = "\u2E04";
export const DEL_CLOSE = "\u2E05";
export const BLOCK_DEL = "\u2E00";
export const BLOCK_ADD = "\u2E01";

export const ANY_MARK = /[\u2E00-\u2E05]/g;

export type TrackedKind = "add" | "del";

type MdNode = {
  type: string;
  value?: string;
  url?: string;
  title?: string | null;
  alt?: string | null;
  children?: MdNode[];
  data?: Record<string, unknown>;
};

const SPLIT = /([\u2E02-\u2E05])/;
const HAS_MARK = /[\u2E00-\u2E05]/;

function strip(text: string): string {
  return text.replace(ANY_MARK, "");
}

function wrapper(kind: TrackedKind, children: MdNode[], block = false): MdNode {
  return {
    type: "trackedChange",
    data: {
      hName: kind === "add" ? "ins" : "del",
      hProperties: block ? { dataTracked: kind, dataBlock: "" } : { dataTracked: kind },
    },
    children,
  };
}

function version(text: string, keep: TrackedKind): string {
  let mode: TrackedKind | null = null;
  let out = "";
  for (const piece of text.split(SPLIT)) {
    if (piece === ADD_OPEN) mode = "add";
    else if (piece === DEL_OPEN) mode = "del";
    else if (piece === ADD_CLOSE || piece === DEL_CLOSE) mode = null;
    else if (mode === null || mode === keep) out += piece;
  }
  return out;
}

function pieces(text: string, mode: TrackedKind | null): { parts: [TrackedKind | null, string][]; mode: TrackedKind | null } {
  const parts: [TrackedKind | null, string][] = [];
  for (const piece of text.split(SPLIT)) {
    if (piece === ADD_OPEN) mode = "add";
    else if (piece === DEL_OPEN) mode = "del";
    else if (piece === ADD_CLOSE || piece === DEL_CLOSE) mode = null;
    else if (piece) parts.push([mode, piece]);
  }
  return { parts, mode };
}

function phrasing(parent: MdNode, carried: TrackedKind | null): TrackedKind | null {
  let mode = carried;
  const out: MdNode[] = [];
  const push = (node: MdNode, kind: TrackedKind | null) => {
    if (kind === null) {
      out.push(node);
      return;
    }
    const last = out[out.length - 1];
    if (last?.type === "trackedChange" && (last.data?.hProperties as { dataTracked?: string }).dataTracked === kind) last.children?.push(node);
    else out.push(wrapper(kind, [node]));
  };
  for (const child of parent.children ?? []) {
    if (child.type === "text" || child.type === "html" || child.type === "inlineCode") {
      // Raw HTML shows as text in SafeMarkdown, so it is cut like text.
      const type = child.type === "inlineCode" ? "inlineCode" : child.type;
      const found = pieces(child.value ?? "", mode);
      for (const [kind, text] of found.parts) push({ type, value: text }, kind);
      mode = found.mode;
      continue;
    }
    if (typeof child.url === "string") child.url = strip(child.url);
    if (typeof child.title === "string") child.title = strip(child.title);
    if (typeof child.alt === "string") child.alt = strip(child.alt);
    if (child.children) {
      mode = phrasing(child, mode);
      out.push(child);
    } else push(child, mode);
  }
  parent.children = out;
  return mode;
}

const PHRASING_ROOTS = new Set(["paragraph", "heading", "tableCell"]);

function markerOf(node: MdNode): TrackedKind | null {
  if (node.type !== "paragraph" || node.children?.length !== 1) return null;
  const only = node.children[0];
  if (only.type !== "text") return null;
  const value = (only.value ?? "").trim();
  return value === BLOCK_ADD ? "add" : value === BLOCK_DEL ? "del" : null;
}

function blocks(parent: MdNode) {
  const out: MdNode[] = [];
  let pending: TrackedKind | null = null;
  for (const child of parent.children ?? []) {
    const marker = markerOf(child);
    if (marker) {
      pending = marker;
      continue;
    }
    let node = child;
    if (node.type === "code" && HAS_MARK.test(node.value ?? "")) {
      // A code block with a changed line inside (one marked-markdown.ts did not see as a block): both versions whole.
      const value = node.value ?? "";
      const old: MdNode = { ...node, value: version(value, "del") };
      const now: MdNode = { ...node, value: version(value, "add") };
      out.push(wrapper("del", [old], true), wrapper("add", [now], true));
      pending = null;
      continue;
    }
    if (node.type === "html" && HAS_MARK.test(node.value ?? "")) node = { type: "paragraph", children: [{ type: "text", value: node.value }] };
    if (PHRASING_ROOTS.has(node.type)) phrasing(node, null);
    else if (node.children) blocks(node);
    if (typeof node.url === "string") node.url = strip(node.url);
    if (typeof node.title === "string") node.title = strip(node.title);
    out.push(pending ? wrapper(pending, [node], true) : node);
    pending = null;
  }
  parent.children = out;
}

export function remarkTracked() {
  return (tree: MdNode) => blocks(tree);
}
