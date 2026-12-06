import { FolderOpen, type LucideIcon, Paperclip, UserRound, Wrench } from "lucide-react";

import type { FileSource } from "@/lib/outputs";

export const SOURCE_ICON: Record<FileSource, LucideIcon> = { sent: Paperclip, tool: Wrench, outputs: FolderOpen, attached: UserRound };
