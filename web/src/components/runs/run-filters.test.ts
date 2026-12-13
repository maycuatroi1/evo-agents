import { describe, expect, it } from "vitest";

import { defaultFacet, filtersSearch, isFiltered, listQuery, NO_FILTERS, readFilters } from "./run-filters";
import { RUN_STATES, type StateCounts } from "./queries";

const counts = (values: Partial<StateCounts>): StateCounts => ({ ...Object.fromEntries(RUN_STATES.map((state) => [state, 0])), ...values }) as StateCounts;

describe("the runs list's default view", () => {
  it("opens on the running runs, or on the latest runs of every state when none runs", () => {
    expect(defaultFacet(counts({ running: 1 }))).toBe("running");
    expect(defaultFacet(counts({ done: 4, failed: 1 }))).toBeNull();
    const none = defaultFacet(counts({ done: 4 }));
    expect(readFilters(new URLSearchParams(""), none).facet).toBeNull();
    expect(listQuery(readFilters(new URLSearchParams(""), none)).states).toContain("done");
    expect(readFilters(new URLSearchParams(""), "running").facet).toBe("running");
  });

  it("keeps a facet the URL names, and writes no state while the facet is the default", () => {
    expect(readFilters(new URLSearchParams("state=done"), null).facet).toBe("done");
    expect(readFilters(new URLSearchParams("state=all"), "running").facet).toBeNull();
    expect(filtersSearch({ ...NO_FILTERS }, null)).toBe("");
    expect(filtersSearch({ ...NO_FILTERS }, "running")).toBe("?state=all");
    expect(isFiltered({ ...NO_FILTERS }, null)).toBe(false);
  });

  it("drops every filter when cleared, the search and the account included", () => {
    expect(isFiltered({ ...NO_FILTERS, q: "kg" }, null)).toBe(true);
    expect(isFiltered({ ...NO_FILTERS, kind: "local", account: "a" }, "running")).toBe(true);
    expect(NO_FILTERS).toEqual({ facet: null, kind: null, account: "", q: "", page: 1 });
  });
});
