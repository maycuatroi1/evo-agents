"use client";

import { useState } from "react";
import type { SpaceOption } from "./SpacePage";

export function useSpace(spaces: SpaceOption[]) {
  const [slug, setSlug] = useState(spaces[0]?.slug ?? "");
  return { slug, setSlug, space: spaces.find((s) => s.slug === slug) };
}

export function SpaceSelect({ spaces, value, onChange }: { spaces: SpaceOption[]; value: string; onChange: (slug: string) => void }) {
  return (
    <label className="text-sm text-muted">
      Brand space{" "}
      <select value={value} onChange={(e) => onChange(e.target.value)} className="ml-2 rounded-lg border border-line bg-surface px-2 py-1">
        {spaces.map((s) => (
          <option key={s.slug} value={s.slug}>
            {s.name}
          </option>
        ))}
      </select>
    </label>
  );
}

export const card = "rounded-[var(--radius-card)] border border-line bg-surface p-4";
export const button = "rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-on-accent disabled:opacity-50";
export const ghost = "rounded-lg border border-line px-3 py-1.5 text-sm disabled:opacity-50";
export const field = "w-full rounded-lg border border-line bg-surface px-2 py-1 text-sm";
