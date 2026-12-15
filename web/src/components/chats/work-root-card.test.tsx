// @vitest-environment jsdom
import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { WorkCard } from "@/lib/work";
import { renderVi } from "@/test/render";

import { WorkRootCard } from "./work-root-card";

const work = (traceId: number) =>
  ({
    trace_id: traceId,
    system: { id: 1, slug: "crew", project: "demo", name: "Crew" },
    title: "Plan kg: bước 8 và 11",
    status: "done",
    agent: null,
    waiting: null,
    chat_id: 1,
    message_id: traceId,
    work_chat_id: null,
    goal: null,
    done_when: null,
    asks: [],
    decisions: [],
    runs: 2,
    usd: 0.5,
    seconds: 60,
  }) as unknown as WorkCard;

describe("WorkRootCard", () => {
  it("is a named group, not a landmark, so two cards with one title do not clash", () => {
    renderVi(
      <>
        <WorkRootCard work={work(1)} />
        <WorkRootCard work={work(2)} />
      </>,
    );
    expect(screen.queryAllByRole("region", { name: "Plan kg: bước 8 và 11" })).toHaveLength(0);
    expect(screen.getAllByRole("group", { name: "Plan kg: bước 8 và 11" })).toHaveLength(2);
  });
});
