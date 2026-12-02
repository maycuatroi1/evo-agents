import { redirect } from "next/navigation";
import { PilotPrint } from "@/components/pilot/PilotPrint";
import { serverPrefs } from "@/lib/i18n/server";

export const dynamic = "force-dynamic";

/** The printable report of a pilot, with no frame around it. The report route checks the admin again. */
export default async function PilotReportPage({ params, searchParams }: { params: Promise<{ id: string }>; searchParams: Promise<{ from?: string; to?: string }> }) {
  const { login } = await serverPrefs();
  if (!login) redirect("/");
  const [{ id }, q] = await Promise.all([params, searchParams]);
  return <PilotPrint id={id} from={q.from ?? ""} to={q.to ?? ""} />;
}
