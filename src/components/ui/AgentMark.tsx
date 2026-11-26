import { agentById, type AgentId, type AgentShape as Shape } from "@/lib/design/agents";

// An agent is shown by its shape, its colour and its name together; the shape alone still tells agents apart
// for people who do not see the colour, and the name is always there in text or in the accessible name.

function ShapePath({ shape }: { shape: Shape }) {
  switch (shape) {
    case "circle":
      return (
        <>
          <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeWidth="2.4" />
          <circle cx="8" cy="8" r="2" fill="currentColor" />
        </>
      );
    case "square":
      return <rect x="2" y="2" width="12" height="12" rx="2" fill="currentColor" />;
    case "shield":
      return <path d="M8 1.5 13.5 4v4c0 3.2-2.4 5.6-5.5 6.5C4.9 13.6 2.5 11.2 2.5 8V4z" fill="currentColor" />;
    case "diamond":
      return <path d="M8 1 15 8 8 15 1 8z" fill="currentColor" />;
    case "star":
      return <path d="M8 1 9.8 6.2 15 8l-5.2 1.8L8 15l-1.8-5.2L1 8l5.2-1.8z" fill="currentColor" />;
    case "triangle":
      return <path d="M8 2 14.5 13.5h-13z" fill="currentColor" />;
  }
}

/** The shape of an agent in its colour. Decorative unless `label` is set: put the name next to it. */
export function AgentShape({ agent, size = 12, label = false }: { agent: AgentId; size?: number; label?: boolean }) {
  const a = agentById(agent);
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 16 16"
      data-shape={a.shape}
      style={{ color: `var(--${a.color})`, flex: "none" }}
      {...(label ? { role: "img", "aria-label": a.name } : { "aria-hidden": true })}
    >
      <ShapePath shape={a.shape} />
    </svg>
  );
}

/** Shape and name in one line, the way the crew legend and event lines name an agent. */
export function AgentName({ agent, size = 12, strong = false }: { agent: AgentId; size?: number; strong?: boolean }) {
  const a = agentById(agent);
  return (
    <span className="inline-flex items-center gap-1.5">
      <AgentShape agent={agent} size={size} />
      <span className={strong ? "font-semibold" : undefined}>{a.name}</span>
    </span>
  );
}

/** The 30 px tile beside an agent's message in a thread. The message header carries the name. */
export function AgentAvatar({ agent }: { agent: AgentId }) {
  return (
    <span aria-hidden className="flex h-[30px] w-[30px] flex-none items-center justify-center rounded-[9px] border border-line bg-panel-2">
      <AgentShape agent={agent} size={14} />
    </span>
  );
}
