"use client";

import { useTranslations } from "next-intl";

import type { SkillTarget } from "@/lib/chats";
import { cn } from "@/lib/utils";

import { optionId } from "./mention-menu";

export function SkillMenu({
  id,
  options,
  active,
  onPick,
  onHover,
}: {
  id: string;
  options: readonly SkillTarget[];
  active: number;
  onPick: (skill: SkillTarget) => void;
  onHover: (index: number) => void;
}) {
  const t = useTranslations("chats.composer.skill");
  return (
    <div
      id={id}
      role="listbox"
      aria-label={t("label")}
      className="absolute bottom-full left-0 z-50 mb-1.5 max-h-72 w-full max-w-md overflow-y-auto rounded-md border bg-popover p-1 text-popover-foreground shadow-popover"
      data-testid="skill-menu"
    >
      {options.map((skill, index) => (
        <div
          key={skill.name}
          id={optionId(id, index)}
          role="option"
          aria-selected={index === active}
          onMouseDown={(event) => event.preventDefault()}
          onMouseMove={() => onHover(index)}
          onClick={() => onPick(skill)}
          data-testid="skill-option"
          data-name={skill.name}
          className={cn("flex cursor-pointer flex-col rounded-sm px-2 py-1.5 text-sm max-md:min-h-11", index === active ? "bg-surface-selected" : "hover:bg-accent")}
        >
          <span className="flex min-w-0 items-baseline gap-2">
            <span className="truncate font-medium text-foreground">/{skill.name}</span>
            <span className="shrink-0 text-xs text-muted-foreground">{skill.project ?? t("global")}</span>
          </span>
          {skill.description ? <span className="line-clamp-1 text-xs text-muted-foreground">{skill.description}</span> : null}
        </div>
      ))}
    </div>
  );
}
