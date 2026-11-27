import { RulesScreen } from "@/components/rules/RulesScreen";
import { SpacePage } from "@/components/studio/SpacePage";

export const dynamic = "force-dynamic";

/** Brand locks and rules: the library of a space, the words anyone adds, Brand Guardian's checks and the CD's approval. */
export default function Page() {
  return <SpacePage title="page.rules" render={(spaces) => <RulesScreen spaces={spaces} />} />;
}
