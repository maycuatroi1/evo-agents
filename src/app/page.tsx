import Link from "next/link";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { FrameControls } from "@/components/frame/FrameControls";
import { AskBox } from "@/components/thread/AskBox";
import { threadGroups, waitLabel } from "@/components/thread/groups";
import { formatLabel } from "@/components/thread/labels";
import { AgentShape } from "@/components/ui/AgentMark";
import { buttonClass } from "@/components/ui/Button";
import { ThreadList } from "@/components/ui/ThreadList";
import { db } from "@/db/client";
import { spacesOf } from "@/lib/create/spaces";
import { agentById } from "@/lib/design/agents";
import { serverPrefs } from "@/lib/i18n/server";
import { RETURN_COOKIE } from "@/lib/mcp/oauth";
import { resolveSession } from "@/lib/session";
import { inboxOf } from "@/lib/thread/inbox";

export const dynamic = "force-dynamic";

const label = "m-0 font-mono text-[11px] font-medium uppercase tracking-[.08em] text-ink-3";

// Home: what waits on the person across their threads, what the crew is doing now, the latest artifacts, and the box
// that starts a new thread.
export default async function Home() {
  const { t, login, name } = await serverPrefs();
  if (!login) {
    // Signed in, but held until two-step verification is set up as the organization requires.
    if ((await resolveSession())?.kind === "mfa-setup") redirect("/account/security");
    return (
      <main className="grid min-h-dvh place-items-center p-6">
        <div className="flex w-full max-w-md flex-col items-start gap-5">
          <span aria-hidden className="flex h-10 w-10 items-center justify-center rounded-[10px] bg-signal text-sm font-bold text-on-signal">
            CW
          </span>
          <h1 className="m-0 font-serif text-4xl font-medium leading-tight tracking-[-0.01em]">{t("app.name")}</h1>
          <p className="m-0 text-ink-2">{t("signin.lead")}</p>
          <a href="/sign-in" className={buttonClass("primary", "md", "h-11 px-5")}>
            {t("auth.signIn.title")}
          </a>
          <FrameControls signedIn={false} />
        </div>
      </main>
    );
  }
  if ((await cookies()).has(RETURN_COOKIE)) redirect("/api/mcp/oauth/resume");
  const [inbox, spaces] = await Promise.all([inboxOf(db(), login), spacesOf(db(), login)]);
  const needs = inbox.threads.filter((th) => th.waiting.length > 0);
  return (
    <Frame bleed>
      <div className="grid min-h-[calc(100dvh-57px)] grid-cols-1 lg:grid-cols-[248px_minmax(0,1fr)]">
        <div className="hidden border-r border-line lg:block">
          <ThreadList groups={threadGroups(t, inbox.threads)} newHref="/create" />
        </div>
        <div className="mx-auto flex w-full max-w-[820px] flex-col gap-8 px-4 py-6 md:px-8 md:py-10">
          <div className="flex flex-col gap-3">
            <h1 className="m-0 font-serif text-[30px] font-medium leading-[1.15] tracking-[-0.01em] md:text-[38px]">{t("home.greeting", { name: name ?? login })}</h1>
            <p className="m-0 max-w-prose text-base leading-relaxed text-ink-2">{t("home.summary", { working: inbox.crew.length, waiting: needs.length })}</p>
          </div>
          <AskBox spaces={spaces} />

          <section aria-labelledby="home-waiting" className="flex flex-col gap-2.5">
            <h2 id="home-waiting" className={label}>
              {t("waiting.title")}
            </h2>
            {needs.length === 0 ? (
              <p className="m-0 text-sm text-ink-2">{t("home.nothingWaiting")}</p>
            ) : (
              <ul className="m-0 flex list-none flex-col gap-2 p-0">
                {needs.map((th) => (
                  <li key={th.id}>
                    <Link
                      href={th.waiting.includes("signoff") ? `/create/${th.id}/approve` : `/create/${th.id}`}
                      className="flex min-h-11 flex-col gap-1 rounded-xl border border-warn bg-warn-soft p-3.5 text-ink no-underline hover:text-ink"
                    >
                      <span className="text-xs text-ink-2">{th.agent ? agentById(th.agent).name : th.spaceName}</span>
                      <span className="text-sm font-semibold">{th.title}</span>
                      <span className="text-[13px] text-ink-2">{th.waiting.map((w) => waitLabel(t, w)).join(", ")}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {inbox.expiring.length > 0 && (
            <section aria-labelledby="home-expiring" className="flex flex-col gap-2.5">
              <h2 id="home-expiring" className={label}>
                {t("home.expiring")}
              </h2>
              <ul className="m-0 flex list-none flex-col gap-2 p-0">
                {inbox.expiring.map((n) => (
                  <li key={`${n.kind}-${n.id}`}>
                    <Link
                      href={n.kind === "rights" ? `/library/assets?space=${encodeURIComponent(n.space)}` : `/library/brain?space=${encodeURIComponent(n.space)}`}
                      className="flex min-h-11 flex-col gap-1 rounded-xl border border-warn bg-warn-soft p-3.5 text-ink no-underline hover:text-ink"
                    >
                      <span className="text-xs text-ink-2">{t(`home.expiring.${n.kind}`)}</span>
                      <span className="text-sm font-semibold">{n.title}</span>
                      <span className="text-[13px] text-ink-2">{t("home.expiring.item", { space: n.space, until: n.until, days: n.days })}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          )}

          <section aria-labelledby="home-crew" className="flex flex-col gap-2.5">
            <h2 id="home-crew" className={label}>
              {t("home.crewNow")}
            </h2>
            {inbox.crew.length === 0 ? (
              <p className="m-0 text-sm text-ink-2">{t("home.crewIdle")}</p>
            ) : (
              <ul className="m-0 flex list-none flex-col rounded-[14px] border border-line bg-panel px-3.5 py-1">
                {inbox.crew.map((c) => (
                  <li key={`${c.thread}-${c.task}`} className="border-b border-line py-2.5 last:border-b-0">
                    <Link href={`/create/${c.thread}`} className="flex min-h-9 gap-2.5 text-ink no-underline hover:text-ink">
                      <span className="mt-1">
                        <AgentShape agent={c.agent} size={12} />
                      </span>
                      <span className="text-[13px]">
                        <strong className="font-semibold">{agentById(c.agent).name}</strong>: {c.task}
                        <span className="block text-ink-2">{c.title}</span>
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section aria-labelledby="home-recent" className="flex flex-col gap-2.5">
            <h2 id="home-recent" className={label}>
              {t("home.recent")}
            </h2>
            {inbox.recent.length === 0 ? (
              <p className="m-0 text-sm text-ink-2">{t("home.noArtifacts")}</p>
            ) : (
              <ul className="m-0 grid list-none gap-2.5 p-0 [grid-template-columns:repeat(auto-fill,minmax(200px,1fr))]">
                {inbox.recent.map((r) => (
                  <li key={r.id}>
                    <Link
                      href={`/create/${r.campaign}`}
                      className="flex h-full flex-col gap-1.5 rounded-xl border border-line bg-panel p-3.5 text-ink no-underline transition-colors duration-150 hover:border-line-2 hover:text-ink"
                    >
                      <span className="font-mono text-[11px] text-ink-3">
                        {formatLabel(t, r.format)} v{r.version}
                      </span>
                      <span className="text-[13px] font-semibold">{r.title}</span>
                      {r.excerpt && <span className="line-clamp-3 text-xs text-ink-2">{r.excerpt}</span>}
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </div>
    </Frame>
  );
}
