"use client";

import { useT } from "./PrefsProvider";

/** An on/off switch with its words beside it, like "Agent events" in the header of a thread. */
export function Switch({ checked, onChange, label }: { checked: boolean; onChange: (checked: boolean) => void; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      onClick={() => onChange(!checked)}
      className="inline-flex h-8 cursor-pointer items-center gap-2 rounded-[9px] border border-line px-2.5 text-xs font-semibold text-ink-2 transition-colors duration-150 hover:bg-hover hover:text-ink"
    >
      <span aria-hidden className={`relative h-3.5 w-[26px] rounded-full transition-colors duration-150 ${checked ? "bg-signal" : "bg-field"}`}>
        <span
          className={`absolute top-0.5 h-2.5 w-2.5 rounded-full transition-[left] duration-150 ${checked ? "left-3.5 bg-on-signal" : "left-0.5 bg-ink"}`}
        />
      </span>
      {label}
    </button>
  );
}

/** The switch that shows or hides the tool calls and steps of the agents in a thread. */
export function AgentEventsSwitch({ checked, onChange }: { checked: boolean; onChange: (checked: boolean) => void }) {
  return <Switch checked={checked} onChange={onChange} label={useT()("events.switch")} />;
}
