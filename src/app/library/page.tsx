import Link from "next/link";
import { redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { LIBRARY } from "@/lib/design/nav";
import { serverPrefs } from "@/lib/i18n/server";

export const dynamic = "force-dynamic";

/** The Library section: the brand brain, P.O.P prompts, the dashboard and approvals, each still its own page. */
export default async function LibraryPage() {
  const { t, login } = await serverPrefs();
  if (!login) redirect("/");
  return (
    <Frame>
      <div className="mx-auto flex w-full max-w-[1080px] flex-col gap-6">
        <div>
          <h1 className="m-0 text-2xl font-semibold">{t("nav.library")}</h1>
          <p className="mt-2 text-ink-2">{t("library.lead")}</p>
        </div>
        <ul className="m-0 grid list-none gap-3 p-0 [grid-template-columns:repeat(auto-fit,minmax(220px,1fr))]">
          {LIBRARY.map((item) => (
            <li key={item.href}>
              <Link
                href={item.href}
                className="flex h-full flex-col gap-1.5 rounded-[14px] border border-line bg-panel p-4 text-ink no-underline transition-colors duration-150 hover:border-line-2 hover:text-ink"
              >
                <span className="font-semibold">{t(item.titleKey)}</span>
                <span className="text-[13px] text-ink-2">{t(item.bodyKey)}</span>
              </Link>
            </li>
          ))}
        </ul>
      </div>
    </Frame>
  );
}
