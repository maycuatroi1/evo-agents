type MdNode = { type: string; value?: string; children?: MdNode[] };

const COMMENTS = /^\s*(?:<!--[\s\S]*?-->\s*)+$/;
const BREAK = /^\s*<br\s*\/?>\s*$/i;

export function remarkHtmlNotes() {
  const walk = (node: MdNode) => {
    if (!node.children) return;
    node.children = node.children.flatMap((child): MdNode[] => {
      if (child.type !== "html") {
        walk(child);
        return [child];
      }
      if (COMMENTS.test(child.value ?? "")) return [];
      return BREAK.test(child.value ?? "") ? [{ type: "break" }] : [child];
    });
  };
  return (tree: MdNode) => walk(tree);
}
