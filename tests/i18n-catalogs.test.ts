import { describe, expect, it } from "vitest";
import { CATALOGS, DEFAULT_LOCALE, LOCALES, translate } from "@/lib/i18n";
import { DEFAULT_PREFS, readPrefs, writePrefs } from "@/lib/prefs";

// The interface speaks Vietnamese by default and English on request, from two catalogs with one key set.

const placeholders = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

describe("the i18n catalogs", () => {
  it("has Vietnamese and English", () => {
    expect([...LOCALES].sort()).toEqual(["en", "vi"]);
  });

  it("gives vi and en the same keys", () => {
    expect(Object.keys(CATALOGS.en).sort()).toEqual(Object.keys(CATALOGS.vi).sort());
    expect(Object.keys(CATALOGS.vi).length).toBeGreaterThan(0);
  });

  it.each(LOCALES)("has no empty value in %s", (locale) => {
    const empty = Object.entries(CATALOGS[locale]).filter(([, v]) => typeof v !== "string" || v.trim() === "");
    expect(empty).toEqual([]);
  });

  it("uses the same placeholders in both languages", () => {
    const differ = Object.keys(CATALOGS.vi).filter(
      (k) => placeholders(CATALOGS.vi[k as keyof typeof CATALOGS.vi]).join() !== placeholders(CATALOGS.en[k as keyof typeof CATALOGS.en]).join(),
    );
    expect(differ).toEqual([]);
  });

  it("defaults to Vietnamese", () => {
    expect(DEFAULT_LOCALE).toBe("vi");
    expect(DEFAULT_PREFS.locale).toBe("vi");
    expect(readPrefs(undefined, "linh").locale).toBe("vi");
    expect(translate(DEFAULT_LOCALE, "nav.library")).toBe(CATALOGS.vi["nav.library"]);
  });

  it("fills placeholders", () => {
    expect(translate("en", "home.greeting", { name: "Linh" })).toBe("Hello, Linh.");
    expect(translate("vi", "home.greeting", { name: "Linh" })).toBe("Chào Linh.");
  });

  it("remembers the language per person", () => {
    let raw = writePrefs(undefined, "linh", { theme: "dark", locale: "en" });
    raw = writePrefs(raw, "an", { theme: "light", locale: "vi" });
    expect(readPrefs(raw, "linh")).toEqual({ theme: "dark", locale: "en" });
    expect(readPrefs(raw, "an")).toEqual({ theme: "light", locale: "vi" });
    expect(readPrefs(raw, "someone-new")).toEqual(DEFAULT_PREFS);
    expect(readPrefs("not json", "linh")).toEqual(DEFAULT_PREFS);
  });
});
