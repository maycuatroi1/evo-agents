import { PopLibrary } from "@/components/studio/PopLibrary";
import { SpacePage } from "@/components/studio/SpacePage";

export const dynamic = "force-dynamic";

export default function Page() {
  return <SpacePage title="P.O.P prompts" render={(spaces) => <PopLibrary spaces={spaces} />} />;
}
