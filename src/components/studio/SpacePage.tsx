import { redirect } from "next/navigation";
import type { ReactNode } from "react";
import { Frame } from "@/components/frame/Frame";
import { db } from "@/db/client";
import { spacesOf } from "@/lib/create/spaces";
import type { MessageKey } from "@/lib/i18n";
import { serverPrefs } from "@/lib/i18n/server";
import { currentSession } from "@/lib/session";

export interface SpaceOption {
  slug: string;
  name: string;
  role: string;
}

/** A signed-in page of the studio that works on one brand space at a time. */
export async function SpacePage({ title, render }: { title: MessageKey; render: (spaces: SpaceOption[]) => ReactNode }) {
  const session = await currentSession();
  if (!session) redirect("/");
  const [spaces, { t }] = await Promise.all([spacesOf(db(), session.login), serverPrefs()]);
  return (
    <Frame>
      <div className="mx-auto w-full max-w-[1280px]">
        <h1 className="m-0 text-2xl font-semibold">{t(title)}</h1>
        {spaces.length === 0 ? <p className="mt-4 text-muted">{t("space.none")}</p> : render(spaces)}
      </div>
    </Frame>
  );
}
