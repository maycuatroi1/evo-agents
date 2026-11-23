import { NAV } from "@/lib/studio";

export function Sidebar({ open }: { open: boolean }) {
  return (
    <nav
      aria-label="Workspace"
      aria-hidden={!open}
      className={`shrink-0 overflow-y-auto border-r border-line bg-surface/70 backdrop-blur transition-[width,opacity] duration-200 ${
        open ? "w-64 opacity-100" : "pointer-events-none w-0 border-r-0 opacity-0"
      }`}
    >
      <div className="w-64 p-3">
        {NAV.map((g) => (
          <div key={g.group} className="mb-4">
            <h2 className="px-2 pb-1 text-xs font-semibold uppercase tracking-wide text-muted">{g.group}</h2>
            <ul>
              {g.items.map((i) => (
                <li key={i.href}>
                  <a
                    href={i.href}
                    tabIndex={open ? 0 : -1}
                    className="block rounded-lg px-2 py-1.5 text-sm hover:bg-accent-soft"
                  >
                    {i.label}
                  </a>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </nav>
  );
}
