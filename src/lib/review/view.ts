import type { Db } from "@/db/client";
import type { Role } from "@/db/access";
import { signers } from "../thread/record";
import { approvable } from "./gates";
import { canSignNow } from "./signoff";
import type { reviewOf } from "./store";

/** What GET /review and the DLP check answer: the review, the names of the signers and of the people levels name,
 * the viewer's role and member id, whether the gates pass and whether the viewer may sign the next level. The screens
 * read the chain from here, not from a copy of their own. */
export async function reviewView(db: Db, review: Awaited<ReturnType<typeof reviewOf>>, login: string, role: Role) {
  const ids = [...review.signoff.signed.map((x) => x.actorId), ...review.config.chain.map((l) => l.assignee).filter((x): x is string => Boolean(x))];
  const people = await signers(db, ids, login);
  const canSign = canSignNow(review.signoff, people.me ? { id: people.me, role } : null) && review.heads.length > 0;
  return { ...review, ...people, role, gatesPassed: approvable(review.gates, review.placeholders), canSign };
}
