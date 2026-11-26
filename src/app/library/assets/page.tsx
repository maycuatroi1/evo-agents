import { AssetsStore } from "@/components/thread/AssetsStore";
import { SpacePage } from "@/components/studio/SpacePage";

export const dynamic = "force-dynamic";

export default function Page() {
  return <SpacePage title="page.assets" render={(spaces) => <AssetsStore spaces={spaces} />} />;
}
