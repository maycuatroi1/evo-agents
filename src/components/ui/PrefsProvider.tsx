"use client";

import { useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import type { Theme } from "@/lib/design/tokens";
import { translator, type Locale, type Translate } from "@/lib/i18n";
import { PREFS_COOKIE, PREFS_MAX_AGE, PREFS_STORAGE, hasPrefs, readPrefs, writePrefs, type Prefs } from "@/lib/prefs";

interface PrefsContext extends Prefs {
  t: Translate;
  setTheme: (theme: Theme) => void;
  setLocale: (locale: Locale) => void;
}

const Ctx = createContext<PrefsContext | null>(null);

function cookieValue(): string | undefined {
  return document.cookie
    .split("; ")
    .find((c) => c.startsWith(`${PREFS_COOKIE}=`))
    ?.slice(PREFS_COOKIE.length + 1);
}

function persist(login: string | null, prefs: Prefs) {
  const value = writePrefs(cookieValue(), login, prefs);
  const secure = location.protocol === "https:" ? "; Secure" : "";
  document.cookie = `${PREFS_COOKIE}=${value}; Path=/; Max-Age=${PREFS_MAX_AGE}; SameSite=Lax${secure}`;
  try {
    localStorage.setItem(PREFS_STORAGE, writePrefs(localStorage.getItem(PREFS_STORAGE), login, prefs));
  } catch {
    // Storage can be off (private mode, policy); the cookie still holds the choice.
  }
}

function apply(prefs: Prefs) {
  document.documentElement.dataset.theme = prefs.theme;
  document.documentElement.lang = prefs.locale;
}

/** Theme and language of the person, rendered by the server first and changed here without a reload. */
export function PrefsProvider({ initial, login, children }: { initial: Prefs; login: string | null; children: ReactNode }) {
  const router = useRouter();
  const [prefs, setPrefs] = useState(initial);

  const change = useCallback(
    (next: Prefs) => {
      setPrefs(next);
      apply(next);
      persist(login, next);
      // Server components render their strings in the chosen language on the next request.
      if (next.locale !== prefs.locale) router.refresh();
    },
    [login, prefs.locale, router],
  );

  // The cookie was cleared but localStorage remembers this person: restore it once.
  useEffect(() => {
    try {
      const stored = localStorage.getItem(PREFS_STORAGE);
      if (!hasPrefs(cookieValue(), login) && hasPrefs(stored, login)) {
        const remembered = readPrefs(stored, login);
        if (remembered.theme !== initial.theme || remembered.locale !== initial.locale) change(remembered);
        else persist(login, remembered);
      }
    } catch {
      // No storage: nothing to restore.
    }
    // Only on the first render of the page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const value = useMemo<PrefsContext>(
    () => ({
      ...prefs,
      t: translator(prefs.locale),
      setTheme: (theme) => change({ ...prefs, theme }),
      setLocale: (locale) => change({ ...prefs, locale }),
    }),
    [prefs, change],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function usePrefs(): PrefsContext {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("usePrefs outside PrefsProvider");
  return ctx;
}

export function useT(): Translate {
  return usePrefs().t;
}
