import { ReviewBoard } from "@/components/studio/ReviewBoard";
import { SpacePage } from "@/components/studio/SpacePage";

export const dynamic = "force-dynamic";

export default function Page() {
  return <SpacePage title="page.review" render={(spaces) => <ReviewBoard spaces={spaces} />} />;
}
