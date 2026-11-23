import { describe, expect, it } from "vitest";
import { EventBus, forSpace, type HubEvent } from "@/lib/events";

const event = (project: string, data: Record<string, unknown> = {}): HubEvent => ({
  id: `d-${project}`,
  event: "task.result",
  project,
  created_at: "2026-11-23T00:00:00Z",
  data,
});

describe("hub events per brand space", () => {
  it("passes only the space's own project", () => {
    expect(forSpace(event("lumen-studio"), "lumen-studio")).not.toBeNull();
    expect(forSpace(event("northwind-ads"), "lumen-studio")).toBeNull();
    expect(forSpace(event("lumen-studio"), null)).toBeNull();
  });

  it("sends the ids an event names, never its payload", () => {
    const out = forSpace(event("lumen-studio", { task_id: 812, run_id: "r-9", output: "secret draft", state: "done" }), "lumen-studio");
    expect(out).toEqual({ id: "d-lumen-studio", event: "task.result", created_at: "2026-11-23T00:00:00Z", ids: { task_id: 812, run_id: "r-9" } });
  });

  it("gives each subscriber of a space only its events", () => {
    const bus = new EventBus();
    const lumen: unknown[] = [];
    const northwind: unknown[] = [];
    bus.subscribe((e) => forSpace(e, "lumen-studio") && lumen.push(e.id));
    bus.subscribe((e) => forSpace(e, "northwind-ads") && northwind.push(e.id));
    bus.publish(event("lumen-studio"));
    bus.publish(event("northwind-ads"));
    expect([lumen, northwind]).toEqual([["d-lumen-studio"], ["d-northwind-ads"]]);
  });
});
