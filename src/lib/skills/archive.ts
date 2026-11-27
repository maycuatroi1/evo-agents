import { gunzipSync, gzipSync, inflateRawSync } from "node:zlib";

// The packages a skill comes in, read without running anything: a .tar.gz (or .tgz) or a .zip an admin uploads for a
// VPC with no way out, and the bundle the hub takes for a skill version, a deterministic tar.gz (sorted paths, mode
// 0644, mtime 0, no owner) whose SKILL.md is at the top, as evo_agents.hub.skills.read_bundle checks it. Links,
// devices and anything else that is not a regular file or a directory stop the read.

export const MAX_PACKAGE = 10 * 1024 * 1024; // the hub's limit of a skill bundle, and of an upload here
export const MAX_UNPACKED = 32 * 1024 * 1024;
export const MAX_ENTRIES = 2000;

/** A file of a package: its path relative to the package's top, its bytes, and whether any execute bit was set. */
export interface RawFile {
  path: string;
  data: Buffer;
  executable: boolean;
}

export class ArchiveError extends Error {}

/** Why a path cannot be in a package, or null: relative, no empty, "." or ".." part, no backslash or control. */
export function pathProblem(path: string): string | null {
  if (!path || path.startsWith("/") || /^[A-Za-z]:/.test(path)) return "an absolute path";
  if (path.includes("\\")) return "a backslash";
  // eslint-disable-next-line no-control-regex
  if (/[\x00-\x1f\x7f]/.test(path)) return "a control character";
  if (Buffer.byteLength(path) > 1024) return "a path over 1024 bytes";
  if (path.split("/").some((p) => p === "" || p === "." || p === "..")) return "an empty, '.' or '..' part";
  return null;
}

function add(out: RawFile[], total: { n: number }, path: string, data: Buffer, executable: boolean) {
  const problem = pathProblem(path);
  if (problem) throw new ArchiveError(`the package holds ${JSON.stringify(path)}: ${problem}`);
  if (out.length >= MAX_ENTRIES) throw new ArchiveError(`the package holds over ${MAX_ENTRIES} files`);
  total.n += data.length;
  if (total.n > MAX_UNPACKED) throw new ArchiveError(`the files of the package are over ${MAX_UNPACKED / 1048576} MiB together`);
  if (out.some((f) => f.path.toLowerCase() === path.toLowerCase())) throw new ArchiveError(`the package holds ${JSON.stringify(path)} twice`);
  out.push({ path, data, executable });
}

const cstr = (b: Buffer, from: number, len: number) => {
  const s = b.subarray(from, from + len);
  const end = s.indexOf(0);
  return (end === -1 ? s : s.subarray(0, end)).toString("utf8");
};
const octal = (b: Buffer, from: number, len: number) => parseInt(cstr(b, from, len).trim() || "0", 8);

/** The pax records of an extended header: `path` is the one this reader uses. */
function paxRecords(data: Buffer): Record<string, string> {
  const out: Record<string, string> = {};
  let i = 0;
  while (i < data.length) {
    const sp = data.indexOf(0x20, i);
    if (sp === -1) break;
    const len = parseInt(data.subarray(i, sp).toString("utf8"), 10);
    if (!len) break;
    const rec = data.subarray(sp + 1, i + len - 1).toString("utf8");
    const eq = rec.indexOf("=");
    if (eq > 0) out[rec.slice(0, eq)] = rec.slice(eq + 1);
    i += len;
  }
  return out;
}

/** The regular files of a tar, gzip-compressed or not. With `skipLinks` (a Git tree, whose links are never
 * followed), a symbolic or hard link is left out instead of stopping the read. */
/** A tar header's checksum: the byte sum with the checksum field read as spaces. */
function checksumOk(h: Buffer): boolean {
  let sum = 0;
  for (let i = 0; i < 512; i++) sum += i >= 148 && i < 156 ? 0x20 : h[i]!;
  return octal(h, 148, 8) === sum;
}

export function readTar(input: Buffer, opts: { skipLinks?: boolean } = {}): RawFile[] {
  let tar: Buffer;
  try {
    tar = input[0] === 0x1f && input[1] === 0x8b ? gunzipSync(input, { maxOutputLength: MAX_UNPACKED + 1024 * 1024 }) : input;
  } catch {
    throw new ArchiveError("not a readable gzip file");
  }
  const out: RawFile[] = [];
  const total = { n: 0 };
  let off = 0;
  let longName: string | null = null;
  let pax: Record<string, string> = {};
  if (tar.length < 512) throw new ArchiveError("not a .tar.gz or .zip package");
  while (off + 512 <= tar.length) {
    const h = tar.subarray(off, off + 512);
    if (h.every((x) => x === 0)) break;
    if (!checksumOk(h)) throw new ArchiveError(off === 0 ? "not a .tar.gz or .zip package" : "the package is damaged");
    const size = octal(h, 124, 12);
    const type = String.fromCharCode(h[156] || 0x30);
    const mode = octal(h, 100, 8);
    const prefix = h.subarray(257, 263).toString("latin1").startsWith("ustar") ? cstr(h, 345, 155) : "";
    let name = longName ?? pax.path ?? (prefix ? `${prefix}/${cstr(h, 0, 100)}` : cstr(h, 0, 100));
    const body = tar.subarray(off + 512, off + 512 + size);
    if (body.length !== size) throw new ArchiveError(`${JSON.stringify(name)} in the package is cut short`);
    off += 512 + Math.ceil(size / 512) * 512;
    if (type === "L") {
      longName = cstr(body, 0, body.length);
      continue;
    }
    if (type === "x") {
      pax = paxRecords(body);
      continue;
    }
    if (type === "g") continue;
    longName = null;
    pax = {};
    name = name.replace(/^\.\//, "");
    if (type === "5") continue;
    if (opts.skipLinks && (type === "1" || type === "2")) continue;
    if (type !== "0" && type !== "\0" && type !== "7") throw new ArchiveError(`${JSON.stringify(name)} in the package is not a regular file or a directory`);
    if (name === "" || name.endsWith("/")) continue;
    add(out, total, name, Buffer.from(body), (mode & 0o111) !== 0);
  }
  return out;
}

/** The files of a zip: stored or deflated entries, by its central directory. */
export function readZip(zip: Buffer): RawFile[] {
  let eocd = -1;
  for (let i = zip.length - 22; i >= Math.max(0, zip.length - 65_557); i--) {
    if (zip.readUInt32LE(i) === 0x06054b50) {
      eocd = i;
      break;
    }
  }
  if (eocd === -1) throw new ArchiveError("not a readable zip file");
  const count = zip.readUInt16LE(eocd + 10);
  let p = zip.readUInt32LE(eocd + 16);
  const out: RawFile[] = [];
  const total = { n: 0 };
  for (let n = 0; n < count; n++) {
    if (p + 46 > zip.length || zip.readUInt32LE(p) !== 0x02014b50) throw new ArchiveError("the zip's directory is damaged");
    const method = zip.readUInt16LE(p + 10);
    const csize = zip.readUInt32LE(p + 20);
    const usize = zip.readUInt32LE(p + 24);
    const nlen = zip.readUInt16LE(p + 28);
    const elen = zip.readUInt16LE(p + 30);
    const clen = zip.readUInt16LE(p + 32);
    const made = zip.readUInt16LE(p + 4) >> 8;
    const attrs = zip.readUInt32LE(p + 38);
    const local = zip.readUInt32LE(p + 42);
    const name = zip.subarray(p + 46, p + 46 + nlen).toString("utf8");
    p += 46 + nlen + elen + clen;
    if (name.endsWith("/")) continue;
    const unixMode = made === 3 ? attrs >>> 16 : 0;
    const kind = unixMode & 0o170000;
    if (kind !== 0 && kind !== 0o100000) throw new ArchiveError(`${JSON.stringify(name)} in the package is not a regular file or a directory`);
    if (usize > MAX_UNPACKED) throw new ArchiveError(`${JSON.stringify(name)} is over ${MAX_UNPACKED / 1048576} MiB`);
    if (local + 30 > zip.length || zip.readUInt32LE(local) !== 0x04034b50) throw new ArchiveError("the zip's entries are damaged");
    const start = local + 30 + zip.readUInt16LE(local + 26) + zip.readUInt16LE(local + 28);
    if (start + csize > zip.length) throw new ArchiveError(`${JSON.stringify(name)} in the zip runs past its end`);
    const raw = zip.subarray(start, start + csize);
    let data: Buffer;
    if (method === 0) data = Buffer.from(raw);
    else if (method === 8) {
      try {
        data = inflateRawSync(raw, { maxOutputLength: usize + 1 });
      } catch {
        throw new ArchiveError(`${JSON.stringify(name)} in the zip does not inflate`);
      }
    } else throw new ArchiveError(`${JSON.stringify(name)} uses a zip compression this reader does not take`);
    if (data.length !== usize) throw new ArchiveError(`${JSON.stringify(name)} in the package is cut short`);
    add(out, total, name, data, (unixMode & 0o111) !== 0);
  }
  return out;
}

/** An uploaded package, by its first bytes: a zip, else a tar (gzip-compressed or not). */
export function readPackage(data: Buffer): RawFile[] {
  if (data.length > MAX_PACKAGE) throw new ArchiveError(`the package is over ${MAX_PACKAGE / 1048576} MiB`);
  if (data.length >= 4 && data.readUInt32LE(0) === 0x04034b50) return readZip(data);
  return readTar(data);
}

/** The files under `dir` with paths made relative to it; the whole list for "". */
export function under(files: RawFile[], dir: string): RawFile[] {
  if (!dir) return files;
  const pre = `${dir.replace(/\/+$/, "")}/`;
  return files.filter((f) => f.path.startsWith(pre)).map((f) => ({ ...f, path: f.path.slice(pre.length) }));
}

/** A package whose files all sit in one top directory (as GitHub's archives and most zips do), opened one level. */
export function unwrap(files: RawFile[]): RawFile[] {
  const tops = new Set(files.map((f) => f.path.split("/")[0]));
  if (tops.size !== 1 || files.some((f) => !f.path.includes("/"))) return files;
  return under(files, [...tops][0]!);
}

function header(path: string, size: number): Buffer {
  const h = Buffer.alloc(512);
  let name = path;
  let prefix = "";
  if (Buffer.byteLength(name) > 100) {
    const cut = path.lastIndexOf("/", 155);
    if (cut <= 0 || Buffer.byteLength(path.slice(cut + 1)) > 100) throw new ArchiveError(`${JSON.stringify(path)} is too long for the bundle`);
    prefix = path.slice(0, cut);
    name = path.slice(cut + 1);
  }
  h.write(name, 0, 100, "utf8");
  h.write("0000644\0", 100, "latin1");
  h.write("0000000\0", 108, "latin1");
  h.write("0000000\0", 116, "latin1");
  h.write(`${size.toString(8).padStart(11, "0")}\0`, 124, "latin1");
  h.write("00000000000\0", 136, "latin1");
  h.write("        ", 148, "latin1");
  h.write("0", 156, "latin1");
  h.write("ustar\0", 257, "latin1");
  h.write("00", 263, "latin1");
  h.write(prefix, 345, 155, "utf8");
  let sum = 0;
  for (const b of h) sum += b;
  h.write(`${sum.toString(8).padStart(6, "0")}\0 `, 148, "latin1");
  return h;
}

/** The hub bundle of a skill's files: the same files give the same bytes, every one mode 0644. */
export function packBundle(files: { path: string; data: Buffer }[]): Buffer {
  const parts: Buffer[] = [];
  for (const f of [...files].sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0))) {
    const problem = pathProblem(f.path);
    if (problem) throw new ArchiveError(`${JSON.stringify(f.path)}: ${problem}`);
    parts.push(header(f.path, f.data.length), f.data, Buffer.alloc((512 - (f.data.length % 512)) % 512));
  }
  parts.push(Buffer.alloc(1024));
  return gzipSync(Buffer.concat(parts), { level: 9 });
}
