import { webBase } from "./model";
import type { Change } from "./queries";

function isBranchName(name: string): boolean {
  if (!name || name.startsWith("-") || name.startsWith("/") || name.endsWith("/") || name.endsWith(".")) return false;
  return !/[\s\u0000-\u001f\u007f~^:?*[\\]|\.\.|@\{|\/\/|\/\./.test(name);
}

export function branchUrl(origin: string | null | undefined, branch: string | null, forge: Change["forge"]): string | null {
  const base = webBase(origin);
  if (!base || !branch || !forge || !isBranchName(branch)) return null;
  const path = branch.split("/").map(encodeURIComponent).join("/");
  return `${base}/${forge === "gitlab" ? "-/tree" : "tree"}/${path}`;
}
