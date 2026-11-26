import type { ChatItem } from "@/lib/video/thread";
import type { Timeline } from "@/lib/video/timeline";
import type { VideoConnectorView } from "@/lib/video/view";

// What GET /api/campaigns/[id]/video answers, as the browser reads it (dates are strings on the wire).

export interface VideoPin {
  id: string;
  timeMs: number;
  body: string;
  agent: string | null;
  resolved: boolean;
  createdAt: string;
}

export interface VideoRender {
  id: string;
  status: "queued" | "running" | "done" | "failed";
  progress: number;
  aspect: string;
  revision: number;
  assetId: string;
  error: string | null;
  createdAt: string;
}


/** A video or voice connector of the registry, with the mode the gate gives it for the space now. */
export type VideoConnector = VideoConnectorView;

export interface VideoViewData {
  campaign: { id: string; title: string; sop: string; space: string; hubProject: boolean };
  cut: { id: string | null; aspect: string; revision: number; timeline: Timeline };
  pins: VideoPin[];
  chat: ChatItem[];
  renders: VideoRender[];
  connectors: VideoConnector[];
  flags: Record<string, { term: string; reason: string | null }[]>;
  renderReady: boolean;
  canEdit: boolean;
}
