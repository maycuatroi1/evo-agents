import { SkillsScreen } from "@/components/skills/SkillsScreen";
import { SpacePage } from "@/components/studio/SpacePage";

export const dynamic = "force-dynamic";

/** Skills for the crew: the space's library of Agent Skills, reviewed by Compliance and evaluated on the hub, and the
 * authoring tab where the Curator drafts one and a Creative Director approves it. */
export default function Page() {
  return <SpacePage title="page.skills" render={(spaces) => <SkillsScreen spaces={spaces} />} />;
}
