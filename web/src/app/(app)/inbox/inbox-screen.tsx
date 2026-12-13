"use client";

import { InboxPage } from "@/components/inbox/inbox-page";
import { ProjectBoard } from "@/components/loop/decide-page";
import { SlotPanels } from "@/components/plugins/slot-panels";
import type { ApiErrorInfo } from "@/lib/api/errors";

function projectPanels(project: string) {
  return (
    <>
      <ProjectBoard project={project} />
      <SlotPanels project={project} slot="decide" />
    </>
  );
}

export function InboxScreen({ initialError }: { initialError: ApiErrorInfo | null }) {
  return <InboxPage initialError={initialError} projectPanels={projectPanels} />;
}
