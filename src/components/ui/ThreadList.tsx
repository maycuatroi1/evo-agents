"use client";

import Link from "next/link";
import { agentById, type AgentId } from "@/lib/design/agents";
import { AgentShape } from "./AgentMark";
import { buttonClass } from "./Button";
import { useT } from "./PrefsProvider";

export interface ThreadItem {
  id: string;
  /** The campaign's own title, shown as written. */
  title: string;
  href: string;
  /** The agent the latest line comes from, and that line. */
  agent?: AgentId;
  status?: string;
  /** 0 to 1, when the agent reports progress. */
  progress?: number;
}

export interface ThreadGroup {
  label: string;
  threads: ThreadItem[];
}

/** The list of threads at the left of Home and Desk: a new-thread button, then groups such as "Needs you". */
export function ThreadList({ groups, current, newHref }: { groups: ThreadGroup[]; current?: string; newHref?: string }) {
  const t = useT();
  const empty = groups.every((g) => g.threads.length === 0);
  return (
    <nav aria-label={t("threads.label")} className="flex min-w-0 flex-col gap-3.5 border-line bg-panel px-2.5 py-3.5">
      {newHref && (
        <Link href={newHref} className={buttonClass("primary", "md", "h-10 justify-center")}>
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden>
            <path d="M12 5v14M5 12h14" />
          </svg>
          {t("threads.new")}
        </Link>
      )}
      {empty && <p className="px-2 text-[13px] text-ink-3">{t("threads.empty")}</p>}
      {groups
        .filter((g) => g.threads.length > 0)
        .map((g) => (
          <div key={g.label} className="flex flex-col gap-0.5">
            <h2 className="m-0 px-2 pb-1.5 font-mono text-[11px] font-medium uppercase tracking-[.06em] text-ink-3">{g.label}</h2>
            <ul className="m-0 flex list-none flex-col gap-0.5 p-0">
              {g.threads.map((th) => {
                const on = th.id === current;
                return (
                  <li key={th.id}>
                    <Link
                      href={th.href}
                      aria-current={on ? "page" : undefined}
                      className={`block rounded-[10px] border p-2.5 text-ink no-underline transition-colors duration-150 hover:bg-hover hover:text-ink ${
                        on ? "border-line-2 bg-panel-2" : "border-transparent"
                      }`}
                    >
                      <span className="block text-[13px] font-semibold">{th.title}</span>
                      {(th.agent || th.status) && (
                        <span className="mt-1 flex items-center gap-1.5 text-xs text-ink-2">
                          {th.agent && <AgentShape agent={th.agent} size={10} />}
                          {th.agent ? `${agentById(th.agent).name}: ` : ""}
                          {th.status}
                        </span>
                      )}
                      {th.progress !== undefined && (
                        <span aria-hidden className="mt-2 block h-[3px] rounded-sm bg-line">
                          <span
                            className="block h-[3px] rounded-sm"
                            style={{ width: `${Math.round(th.progress * 100)}%`, background: th.agent ? `var(--${agentById(th.agent).color})` : "var(--signal)" }}
                          />
                        </span>
                      )}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
    </nav>
  );
}
