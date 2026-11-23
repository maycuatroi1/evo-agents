import { Dashboard } from "@/components/studio/Dashboard";
import { SpacePage } from "@/components/studio/SpacePage";

export const dynamic = "force-dynamic";

export default function Page() {
  return <SpacePage title="Executive dashboard" render={(spaces) => <Dashboard spaces={spaces} />} />;
}
