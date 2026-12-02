"use client";

import type { Locale } from "@/lib/i18n";
import type { Theme } from "@/lib/design/tokens";
import { Button, buttonClass } from "../ui/Button";
import { ChoiceGroup } from "../ui/ChoiceGroup";
import { usePrefs } from "../ui/PrefsProvider";

/** Theme and language pickers of the header, remembered for the person; and sign-out when signed in. */
export function FrameControls({ signedIn }: { signedIn: boolean }) {
  const { t, theme, locale, setTheme, setLocale } = usePrefs();
  async function signOut() {
    await fetch("/api/auth/logout", { method: "POST" }).catch(() => null);
    window.location.assign("/");
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <ChoiceGroup<Theme>
        size="sm"
        label={t("frame.theme")}
        value={theme}
        onChange={setTheme}
        options={[
          { value: "dark", label: t("frame.theme.dark") },
          { value: "light", label: t("frame.theme.light") },
        ]}
      />
      <ChoiceGroup<Locale>
        size="sm"
        label={t("frame.lang")}
        value={locale}
        onChange={setLocale}
        options={[
          { value: "vi", label: "VI", ariaLabel: t("lang.vi") },
          { value: "en", label: "EN", ariaLabel: t("lang.en") },
        ]}
      />
      {signedIn && (
        <a href="/account/security" className={buttonClass("quiet", "sm")}>
          {t("security.link")}
        </a>
      )}
      {signedIn && (
        <Button size="sm" variant="quiet" onClick={signOut}>
          {t("frame.signOut")}
        </Button>
      )}
    </div>
  );
}
