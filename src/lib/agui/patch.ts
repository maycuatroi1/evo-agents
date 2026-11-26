import type { JsonPatchOperation } from "@ag-ui/core";

// RFC 6902 JSON Patch between two JSON values: what a STATE_DELTA carries, and what a client applies to its snapshot.
// Objects are diffed key by key; an array or a value that changed is replaced whole, which keeps the patch valid
// whatever the client did to its copy's array order.

type Json = null | boolean | number | string | Json[] | { [k: string]: Json };

const escape = (key: string) => key.replace(/~/g, "~0").replace(/\//g, "~1");
const unescape = (part: string) => part.replace(/~1/g, "/").replace(/~0/g, "~");

function isObject(v: unknown): v is Record<string, Json> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function same(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((v, i) => same(v, b[i]));
  if (isObject(a) && isObject(b)) {
    const ka = Object.keys(a);
    return ka.length === Object.keys(b).length && ka.every((k) => k in b && same(a[k], b[k]));
  }
  return false;
}

export function diff(before: unknown, after: unknown, path = ""): JsonPatchOperation[] {
  if (same(before, after)) return [];
  if (!isObject(before) || !isObject(after)) return [{ op: "replace", path, value: after }];
  const ops: JsonPatchOperation[] = [];
  for (const key of Object.keys(before)) {
    if (!(key in after) || after[key] === undefined) ops.push({ op: "remove", path: `${path}/${escape(key)}` });
  }
  for (const [key, value] of Object.entries(after)) {
    if (value === undefined) continue;
    const at = `${path}/${escape(key)}`;
    if (!(key in before) || before[key] === undefined) ops.push({ op: "add", path: at, value });
    else ops.push(...diff(before[key], value, at));
  }
  return ops;
}

function parts(path: string): string[] {
  if (path === "") return [];
  if (!path.startsWith("/")) throw new Error(`bad JSON pointer ${path}`);
  return path.slice(1).split("/").map(unescape);
}

function get(doc: unknown, path: string): unknown {
  let cur = doc;
  for (const p of parts(path)) {
    if (Array.isArray(cur)) cur = cur[Number(p)];
    else if (isObject(cur)) cur = cur[p];
    else throw new Error(`no value at ${path}`);
  }
  return cur;
}

/** Apply a patch to a copy of `doc`: every operation of RFC 6902; a failed `test` or a bad path throws. */
export function applyPatch<T>(doc: T, ops: JsonPatchOperation[]): T {
  let root: unknown = structuredClone(doc);
  const put = (path: string, value: unknown, insert: boolean) => {
    const ps = parts(path);
    if (ps.length === 0) {
      root = value;
      return;
    }
    const parent = get(root, ps.length > 1 ? `/${ps.slice(0, -1).map(escape).join("/")}` : "");
    const last = ps[ps.length - 1]!;
    if (Array.isArray(parent)) {
      const i = last === "-" ? parent.length : Number(last);
      if (insert) parent.splice(i, 0, value);
      else parent[i] = value;
    } else if (isObject(parent)) (parent as Record<string, unknown>)[last] = value;
    else throw new Error(`no parent at ${path}`);
  };
  const remove = (path: string) => {
    const ps = parts(path);
    const parent = get(root, ps.length > 1 ? `/${ps.slice(0, -1).map(escape).join("/")}` : "");
    const last = ps[ps.length - 1]!;
    if (Array.isArray(parent)) parent.splice(Number(last), 1);
    else if (isObject(parent)) delete (parent as Record<string, unknown>)[last];
    else throw new Error(`nothing to remove at ${path}`);
  };
  for (const op of ops) {
    switch (op.op) {
      case "add":
        put(op.path, structuredClone(op.value), true);
        break;
      case "replace":
        put(op.path, structuredClone(op.value), false);
        break;
      case "remove":
        remove(op.path);
        break;
      case "move": {
        const v = get(root, op.from);
        remove(op.from);
        put(op.path, v, true);
        break;
      }
      case "copy":
        put(op.path, structuredClone(get(root, op.from)), true);
        break;
      case "test":
        if (!same(get(root, op.path), op.value)) throw new Error(`test failed at ${op.path}`);
        break;
    }
  }
  return root as T;
}

export type { Json };
