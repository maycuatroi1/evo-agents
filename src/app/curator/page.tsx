import { CuratorBoard } from "@/components/studio/CuratorBoard";
import { SpacePage } from "@/components/studio/SpacePage";

export const dynamic = "force-dynamic";

export default function Page() {
  return <SpacePage title="Curator" render={(spaces) => <CuratorBoard spaces={spaces} />} />;
}
