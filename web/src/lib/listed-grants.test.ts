import { describe, expect, it } from "vitest";

import { listedGrants } from "./listed-grants";

const GRANTS = [
  { project: "atlas", sandboxed: false, archived: false },
  { project: "old", sandboxed: false, archived: true },
  { project: "lab", sandboxed: true, archived: false },
];

describe("listedGrants of archived and sandbox projects", () => {
  it("drops archived projects and, unless shown, sandbox ones", () => {
    expect(listedGrants({ show_sandbox: false, grants: GRANTS }).map((g) => g.project)).toEqual(["atlas"]);
    expect(listedGrants({ show_sandbox: true, grants: GRANTS }).map((g) => g.project)).toEqual(["atlas", "lab"]);
    expect(listedGrants(undefined)).toEqual([]);
  });
});
