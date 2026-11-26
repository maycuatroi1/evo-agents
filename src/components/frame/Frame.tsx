import type { ReactNode } from "react";
import { serverPrefs } from "@/lib/i18n/server";
import { FrameControls } from "./FrameControls";
import { Rail } from "./Rail";

function initials(login: string): string {
  const parts = login.split(/[\s._@-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? parts[0]?.[1] ?? "")).toUpperCase() || "?";
}

/**
 * The frame of every signed-in screen: the vertical rail (Home, Threads, Crew, Video, Curator, Graph, Connectors for
 * admins, Library),
 * a header with the theme and language and the person, and the screen itself. `bleed` drops the padding for
 * screens that lay out their own columns.
 */
export async function Frame({ children, header, bleed = false }: { children: ReactNode; header?: ReactNode; bleed?: boolean }) {
  const { t, login, admin } = await serverPrefs();
  return (
    <div className="flex min-h-dvh flex-col md:flex-row">
      <a
        href="#main"
        className="sr-only-focusable absolute left-2 top-2 z-30 rounded-lg bg-signal px-3 py-2 text-sm font-semibold text-on-signal no-underline"
      >
        {t("frame.skip")}
      </a>
      <Rail admin={admin} />
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex min-h-14 flex-wrap items-center gap-x-4 gap-y-2 border-b border-line bg-panel px-4 py-2.5 md:px-[18px]">
          <div className="flex min-w-0 flex-1 items-center gap-3">{header ?? <span className="hidden font-semibold sm:inline">{t("app.name")}</span>}</div>
          <FrameControls signedIn={!!login} />
          {login && (
            <span
              role="img"
              aria-label={t("frame.user", { login })}
              title={login}
              className="flex h-[30px] w-[30px] items-center justify-center rounded-full border border-line-2 bg-panel-2 text-[11px] font-semibold"
            >
              {initials(login)}
            </span>
          )}
        </header>
        <main id="main" tabIndex={-1} className={`min-w-0 flex-1 outline-none ${bleed ? "" : "px-4 py-6 md:px-8 md:py-8"}`}>
          {children}
        </main>
      </div>
    </div>
  );
}
