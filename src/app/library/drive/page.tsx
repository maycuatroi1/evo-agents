import { DriveScreen } from "@/components/drive/DriveScreen";
import { SpacePage } from "@/components/studio/SpacePage";
import { serverPrefs } from "@/lib/i18n/server";

export const dynamic = "force-dynamic";

export default async function Page() {
  // Only an admin sets up an import; the routes check it again with the person's permission profile.
  const { admin, hubAdmin } = await serverPrefs();
  return <SpacePage title="page.drive" render={(spaces) => <DriveScreen spaces={spaces} admin={admin || hubAdmin} />} />;
}
