import type { SystemOut } from "@/lib/systems";

import type { DesignerSlots } from "./slots";

export type DesignerProps = { project: string; system: SystemOut; slots: DesignerSlots };

export const DESIGNER_FRAME = "flex h-[calc(100dvh-13rem)] min-h-[560px] flex-col overflow-hidden rounded-md border bg-card shadow-raised";
