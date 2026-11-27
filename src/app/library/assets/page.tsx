import { AssetsScreen } from "@/components/assets/AssetsScreen";
import { SpacePage } from "@/components/studio/SpacePage";

export const dynamic = "force-dynamic";

export default function Page() {
  return <SpacePage title="page.assets" render={(spaces) => <AssetsScreen spaces={spaces} />} />;
}
