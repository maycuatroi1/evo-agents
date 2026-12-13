import { redirect } from "next/navigation";

type Props = {
  params: Promise<{ project: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

export default async function ProjectSignalsRoute({ params, searchParams }: Props) {
  const { project } = await params;
  const search = new URLSearchParams({ tab: "signals" });
  for (const [name, value] of Object.entries(await searchParams)) {
    if (typeof value === "string") search.set(name, value);
  }
  redirect(`/p/${project}/goals?${search.toString()}`);
}
