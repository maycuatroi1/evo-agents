export type CodeLink = { code: string; href: string };

export type SplitCodes = (text: string) => (string | CodeLink)[];

type MdNode = { type: string; value?: string; children?: MdNode[]; data?: Record<string, unknown> };

const LEFT = new Set(["code", "link", "linkReference", "image", "imageReference", "html", "definition"]);

function codeLink(href: string, children: MdNode[]): MdNode {
  return { type: "codeLink", data: { hName: "a", hProperties: { href, dataCode: "" } }, children };
}

export function remarkCodeLinks(split: SplitCodes) {
  const walk = (node: MdNode) => {
    if (!node.children || LEFT.has(node.type)) return;
    node.children = node.children.flatMap((child): MdNode[] => {
      if (child.type === "inlineCode") {
        const [whole, ...rest] = split(child.value ?? "");
        return whole && typeof whole !== "string" && rest.length === 0 ? [codeLink(whole.href, [child])] : [child];
      }
      if (child.type !== "text") {
        walk(child);
        return [child];
      }
      const pieces = split(child.value ?? "");
      if (pieces.length === 1 && typeof pieces[0] === "string") return [child];
      return pieces.map((piece) =>
        typeof piece === "string" ? { type: "text", value: piece } : codeLink(piece.href, [{ type: "text", value: piece.code }]),
      );
    });
  };
  return (tree: MdNode) => walk(tree);
}
