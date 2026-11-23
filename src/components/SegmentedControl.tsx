"use client";

import { useId } from "react";

interface Props<T extends string> {
  label: string;
  value: T;
  options: readonly { value: T; label: string }[];
  onChange: (value: T) => void;
}

/** The floating segmented control of the Light Studio toolbar: one radio group, arrow keys move within it. */
export function SegmentedControl<T extends string>({ label, value, options, onChange }: Props<T>) {
  const name = useId();
  return (
    <div
      role="radiogroup"
      aria-label={label}
      className="inline-flex rounded-full border border-line bg-surface/80 p-0.5 shadow-sm backdrop-blur"
    >
      {options.map((o) => (
        <label
          key={o.value}
          className={`cursor-pointer rounded-full px-3 py-1 text-sm transition-colors ${
            o.value === value ? "bg-accent text-white" : "text-muted hover:text-ink"
          }`}
        >
          <input
            type="radio"
            className="sr-only"
            name={name}
            value={o.value}
            checked={o.value === value}
            onChange={() => onChange(o.value)}
          />
          {o.label}
        </label>
      ))}
    </div>
  );
}
