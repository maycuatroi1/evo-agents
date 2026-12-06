"use client";

import { BrandMark } from "@/components/brand";
import { AgentAvatar } from "@/components/data/agent-avatar";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import type { ChatAuthor } from "@/lib/chats";
import { cn, initials } from "@/lib/utils";

export const NO_COLOUR = "#6b7383";

export type FaceSize = "sm" | "default" | "lg";

const BOX: Record<FaceSize, string> = { sm: "size-6", default: "size-8", lg: "size-10" };
const LETTERS: Record<FaceSize, string> = { sm: "text-[10px]", default: "text-xs", lg: "text-sm" };

export type Face = Pick<ChatAuthor, "kind" | "name"> & Partial<Pick<ChatAuthor, "login" | "handle" | "color" | "icon_url" | "avatar_url">>;

export function PersonAvatar({ login, src, size = "default", label, className }: { login: string; src?: string | null; size?: FaceSize; label?: string; className?: string }) {
  return (
    <Avatar
      className={cn(BOX[size], className)}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      data-testid="person-avatar"
      data-avatar={src ? "image" : "initial"}
    >
      {src ? <AvatarImage src={src} alt="" /> : null}
      <AvatarFallback className={cn("font-medium select-none", LETTERS[size])}>{initials(login)}</AvatarFallback>
    </Avatar>
  );
}

export function AuthorAvatar({ author, size = "default", className }: { author: Face; size?: FaceSize; className?: string }) {
  if (author.kind === "agent") {
    return (
      <AgentAvatar
        agent={{ name: author.name, handle: author.handle ?? author.name, color: author.color ?? NO_COLOUR, icon_url: author.icon_url ?? null }}
        size={size}
        className={className}
      />
    );
  }
  if (author.kind === "hub") return <BrandMark className={cn(BOX[size], className)} />;
  if (author.kind === "guest") {
    return <span className={cn("block shrink-0 rounded-full border border-dashed", BOX[size], className)} aria-hidden="true" data-testid="guest-face" />;
  }
  return <PersonAvatar login={author.login ?? author.name} src={author.avatar_url} size={size} className={className} />;
}
