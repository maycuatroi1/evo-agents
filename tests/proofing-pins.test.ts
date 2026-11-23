import { describe, expect, it } from "vitest";
import { BP, PinInput, headOf, nextVersion, outsideSafeArea, pinAt, timecode, undoTarget } from "@/lib/create/proofing";

describe("review pins", () => {
  it("takes a frame pin at (x, y) and a timecode pin at a time of the video", () => {
    expect(PinInput.safeParse({ kind: "frame", x: 5000, y: 2500, body: "Logo too small" }).success).toBe(true);
    expect(PinInput.safeParse({ kind: "timecode", timeMs: 12_300, body: "Cut earlier" }).success).toBe(true);
  });
  it("refuses a pin off the artboard, without a place or without a comment", () => {
    expect(PinInput.safeParse({ kind: "frame", x: BP + 1, y: 0, body: "x" }).success).toBe(false);
    expect(PinInput.safeParse({ kind: "frame", x: -1, y: 0, body: "x" }).success).toBe(false);
    expect(PinInput.safeParse({ kind: "frame", body: "x" }).success).toBe(false);
    expect(PinInput.safeParse({ kind: "timecode", timeMs: -5, body: "x" }).success).toBe(false);
    expect(PinInput.safeParse({ kind: "timecode", timeMs: 5, body: "  " }).success).toBe(false);
  });
  it("places a click in basis points of the artboard, whatever its size", () => {
    const rect = { left: 100, top: 50, width: 800, height: 450 };
    expect(pinAt(rect, 500, 275)).toEqual({ x: 5000, y: 5000 });
    expect(pinAt(rect, 100, 50)).toEqual({ x: 0, y: 0 });
    expect(pinAt(rect, 99, 50)).toBeNull();
  });
  it("flags a pin in the 15% legal margin", () => {
    expect(outsideSafeArea({ x: 5000, y: 5000 })).toBe(false);
    expect(outsideSafeArea({ x: 1500, y: 8500 })).toBe(false);
    expect(outsideSafeArea({ x: 1499, y: 5000 })).toBe(true);
    expect(outsideSafeArea({ x: 5000, y: 8501 })).toBe(true);
  });
  it("labels a time as mm:ss.t", () => {
    expect(timecode(0)).toBe("00:00.0");
    expect(timecode(83_450)).toBe("01:23.4");
  });
});

describe("version undo", () => {
  const v = (version: number, reverted = false) => ({ version, reverted });

  it("shows the latest version not undone", () => {
    expect(headOf([])).toBeNull();
    expect(headOf([v(1), v(2), v(3)])?.version).toBe(3);
    expect(headOf([v(1), v(2), v(3, true)])?.version).toBe(2);
  });
  it("undoes the head, step by step, and never the last version left", () => {
    let history = [v(1), v(2), v(3)];
    const undo = () => {
      const t = undoTarget(history);
      if (t) history = history.map((x) => (x.version === t.version ? { ...x, reverted: true } : x));
      return t?.version ?? null;
    };
    expect(undo()).toBe(3);
    expect(headOf(history)?.version).toBe(2);
    expect(undo()).toBe(2);
    expect(undo()).toBeNull();
    expect(headOf(history)?.version).toBe(1);
  });
  it("numbers a new version after the undone ones, so a number never repeats", () => {
    const history = [v(1), v(2, true), v(3, true)];
    expect(nextVersion(history)).toBe(4);
    expect(nextVersion([])).toBe(1);
  });
});
