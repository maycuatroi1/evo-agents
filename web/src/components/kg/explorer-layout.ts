import type { CanvasLayout } from "@/lib/kg/canvas-graph";
import type { Scope } from "@/lib/kg/explorer";

export type ExplorerLayout = CanvasLayout;

export const SCOPE_LAYOUTS: Record<Scope["kind"], readonly ExplorerLayout[]> = {
  overview: ["force", "radial"],
  cluster: ["force", "radial"],
  node: ["force", "radial", "tree"],
};
