import { describe, expect, it } from "vitest";

import { heartbeatBars, lastGap, type MachineHeartbeat, stripMinutes, unrecordedMinutes } from "./heartbeats";

const SINCE = "2026-10-04T07:00:00Z";
const UNTIL = "2026-10-05T07:00:00Z";

function heartbeat(over: Partial<MachineHeartbeat> = {}): MachineHeartbeat {
  return { since: SINCE, until: UNTIL, received: 0, missed: 0, bars: [], gaps: [], gap_count: 0, ...over };
}

describe("machine page heartbeat strip", () => {
  it("reads a bar missed when one minute missed, received when every recorded one had a heartbeat, unknown otherwise", () => {
    const bars = heartbeatBars(
      heartbeat({
        bars: [
          { at: "2026-10-04T07:00:00Z", received: 0, missed: 0 },
          { at: "2026-10-04T07:15:00Z", received: 15, missed: 0 },
          { at: "2026-10-04T07:30:00Z", received: 14, missed: 1 },
          { at: "2026-10-04T07:45:00Z", received: 6, missed: 0 },
        ],
      }),
    );
    expect(bars.map((bar) => bar.state)).toEqual(["unknown", "received", "missed", "received"]);
    expect(bars[1].at).toBe(Date.parse("2026-10-04T07:15:00Z"));
  });

  it("counts the minutes the hub had not recorded as what neither received nor missed", () => {
    expect(stripMinutes(heartbeat())).toBe(1440);
    expect(unrecordedMinutes(heartbeat({ received: 1000, missed: 40 }))).toBe(400);
    expect(unrecordedMinutes(heartbeat({ received: 1440 }))).toBe(0);
  });

  it("names the newest gap", () => {
    expect(lastGap(heartbeat())).toBeNull();
    const gaps = [
      { start: "2026-10-04T09:00:00Z", minutes: 2 },
      { start: "2026-10-05T03:10:00Z", minutes: 7 },
    ];
    expect(lastGap(heartbeat({ gaps, gap_count: 2 }))).toEqual({ start: Date.parse("2026-10-05T03:10:00Z"), minutes: 7 });
  });
});
