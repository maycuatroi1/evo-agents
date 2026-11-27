import type { ReactNode } from "react";
import { serverPrefs } from "@/lib/i18n/server";
import { FrameControls } from "./FrameControls";
import { Rail } from "./Rail";

// First and last word of the name ("Nguyễn Anh Bình" -> NB), or the first two letters of a one-word login.
function initials(name: string): string {
  const parts = name.split(/[\s._@-]+/).filter(Boolean);
  const last = parts.length > 1 ? parts[parts.length - 1]?.[0] : parts[0]?.[1];
  return ((parts[0]?.[0] ?? "") + (last ?? "")).toUpperCase() || "?";
}

/**
 * The frame of every signed-in screen: the vertical rail (Home, Threads, Crew, Video, Curator, Graph, Connectors for
 * admins, Library),
 * a header with the theme and language and the person, and the screen itself. `bleed` drops the padding for
 * screens that lay out their own columns. `fill` holds the frame to the window on a wide screen, so a screen of
 * columns scrolls each column on its own and the page itself never does.
 */
export async function Frame({ children, header, bleed = false, fill = false }: { children: ReactNode; header?: ReactNode; bleed?: boolean; fill?: boolean }) {
  const { t, login, name, admin, hubAdmin, budget } = await serverPrefs();
  return (
    <div className={`flex min-h-dvh flex-col md:flex-row ${fill ? "lg:h-dvh lg:overflow-hidden" : ""}`}>
      <a
        href="#main"
        className="sr-only-focusable absolute left-2 top-2 z-30 rounded-lg bg-signal px-3 py-2 text-sm font-semibold text-on-signal no-underline"
      >
        {t("frame.skip")}
      </a>
      <Rail admin={admin} hubAdmin={hubAdmin} budget={budget} />
      <div className={`flex min-w-0 flex-1 flex-col ${fill ? "lg:min-h-0" : ""}`}>
        <header className="flex min-h-14 flex-wrap items-center gap-x-4 gap-y-2 border-b border-line bg-panel px-4 py-2.5 md:px-[18px]">
          <div className="flex min-w-0 flex-1 items-center gap-3">{header ?? <span className="hidden font-semibold sm:inline">{t("app.name")}</span>}</div>
          <FrameControls signedIn={!!login} />
          {login && (
            <span
              role="img"
              aria-label={t("frame.user", { login: name ?? login })}
              title={name === login ? login : `${name} (${login})`}
              className="flex h-[30px] w-[30px] items-center justify-center rounded-full border border-line-2 bg-panel-2 text-[11px] font-semibold"
            >
              {initials(name ?? login)}
            </span>
          )}
        </header>
        <main id="main" tabIndex={-1} className={`min-w-0 flex-1 outline-none ${bleed ? "" : "px-4 py-6 md:px-8 md:py-8"} ${fill ? "lg:flex lg:min-h-0 lg:flex-col" : ""}`}>
          {children}
        </main>
      </div>
    </div>
  );
}
