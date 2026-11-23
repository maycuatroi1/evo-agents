import { redirect } from "next/navigation";
import type { ReactNode } from "react";
import { AppShell } from "@/components/AppShell";
import { db } from "@/db/client";
import { spacesOf } from "@/lib/create/spaces";
import { currentSession } from "@/lib/session";

export interface SpaceOption {
  slug: string;
  name: string;
  role: string;
}

/** A signed-in page of the studio that works on one brand space at a time. */
export async function SpacePage({ title, render }: { title: string; render: (spaces: SpaceOption[]) => ReactNode }) {
  const session = await currentSession();
  if (!session) redirect("/");
  const spaces = await spacesOf(db(), session.login);
  return (
    <AppShell login={session.login}>
      <h1 className="text-2xl font-semibold">{title}</h1>
      {spaces.length === 0 ? <p className="mt-4 text-muted">You are not in a brand space yet: ask an admin to add you.</p> : render(spaces)}
    </AppShell>
  );
}
