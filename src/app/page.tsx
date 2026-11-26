import Link from "next/link";
import { Frame } from "@/components/frame/Frame";
import { FrameControls } from "@/components/frame/FrameControls";
import { AgentShape } from "@/components/ui/AgentMark";
import { buttonClass } from "@/components/ui/Button";
import { AGENTS } from "@/lib/design/agents";
import { serverPrefs } from "@/lib/i18n/server";

export const dynamic = "force-dynamic";

export default async function Home() {
  const { t, login } = await serverPrefs();
  if (!login) {
    return (
      <main className="grid min-h-dvh place-items-center p-6">
        <div className="flex w-full max-w-md flex-col items-start gap-5">
          <span aria-hidden className="flex h-10 w-10 items-center justify-center rounded-[10px] bg-signal text-sm font-bold text-on-signal">
            CW
          </span>
          <h1 className="m-0 font-serif text-4xl font-medium leading-tight tracking-[-0.01em]">{t("app.name")}</h1>
          <p className="m-0 text-ink-2">{t("signin.lead")}</p>
          <a href="/api/auth/login" className={buttonClass("primary", "md", "h-11 px-5")}>
            {t("signin.action")}
          </a>
          <FrameControls signedIn={false} />
        </div>
      </main>
    );
  }
  return (
    <Frame>
      <div className="mx-auto flex w-full max-w-[820px] flex-col gap-9 md:pt-6">
        <div className="flex flex-col gap-4">
          <h1 className="m-0 font-serif text-[32px] font-medium leading-[1.15] tracking-[-0.01em] md:text-[40px]">{t("home.greeting", { name: login })}</h1>
          <p className="m-0 max-w-prose text-base leading-relaxed text-ink-2">{t("home.lead")}</p>
          <div className="flex flex-wrap gap-2">
            <Link href="/create" className={buttonClass("primary")}>
              {t("home.openThreads")}
            </Link>
            <Link href="/library" className={buttonClass("ghost")}>
              {t("home.openLibrary")}
            </Link>
          </div>
        </div>
        <section aria-labelledby="crew-title" className="flex flex-col gap-2.5">
          <h2 id="crew-title" className="m-0 font-mono text-[11px] font-medium uppercase tracking-[.08em] text-ink-3">
            {t("home.crew")}
          </h2>
          <ul className="m-0 grid list-none gap-0 rounded-[14px] border border-line bg-panel px-3.5 py-1 sm:grid-cols-2">
            {AGENTS.map((a) => (
              <li key={a.id} className="flex gap-2.5 border-b border-line py-2.5 last:border-b-0 sm:[&:nth-last-child(2)]:border-b-0">
                <span className="mt-1">
                  <AgentShape agent={a.id} size={12} />
                </span>
                <span className="text-[13px]">
                  <strong className="font-semibold">{a.name}</strong>
                  <span className="block text-ink-2">{t(`agent.${a.id}.role`)}</span>
                </span>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </Frame>
  );
}
