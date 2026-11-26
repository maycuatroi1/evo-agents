import { BrainAdmin } from "@/components/studio/BrainAdmin";
import { SpacePage } from "@/components/studio/SpacePage";

export const dynamic = "force-dynamic";

export default function Page() {
  return <SpacePage title="page.brandBrain" render={(spaces) => <BrainAdmin spaces={spaces} />} />;
}
