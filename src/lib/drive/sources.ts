import { GetObjectCommand, ListObjectsV2Command, S3Client } from "@aws-sdk/client-s3";
import type { Http } from "../connectors/adapters/types";
import { cleanPath, typeOf, type DriveScope, type SourceItem } from "./model";

// The company drives an import reads. Every call here is a read: a listing or a download, plus the token request a
// sign-in needs. Nothing writes, moves or deletes in a source, and the credential is used for the call only, never
// logged and never named in an error.

export interface Source {
  /** The files under the scope, folders walked, at most `limit`. */
  list(limit: number): Promise<SourceItem[]>;
  read(item: SourceItem): Promise<{ body: AsyncIterable<Uint8Array>; contentType: string }>;
}

/** The source refused the credential: the import needs someone to sign in again. */
export class SignInError extends Error {}

const MAX_DEPTH = 6;

async function ok(res: Response, what: string): Promise<Response> {
  if (res.status === 401 || res.status === 403) throw new SignInError(`${what} refused the credential (${res.status})`);
  if (!res.ok) throw new Error(`${what} answered ${res.status}`);
  return res;
}

function bodyOf(res: Response): AsyncIterable<Uint8Array> {
  if (!res.body) throw new Error("the source sent no content");
  return res.body as unknown as AsyncIterable<Uint8Array>;
}

async function token(http: Http, url: string, form: Record<string, string>, what: string): Promise<string> {
  const res = await http(url, { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" }, body: new URLSearchParams(form).toString() });
  if (res.status === 400 || res.status === 401 || res.status === 403) throw new SignInError(`${what} refused the sign-in (${res.status})`);
  await ok(res, what);
  const out = (await res.json()) as { access_token?: string };
  if (!out.access_token) throw new SignInError(`${what} gave no token`);
  return out.access_token;
}

// SharePoint and OneDrive through Microsoft Graph, with an app registration that holds Files.Read.All or Sites.Selected
// (read): the client credentials flow, then the library's items.
function sharepoint(scope: Extract<DriveScope, { provider: "sharepoint" }>, cred: Record<string, string>, http: Http): Source {
  const GRAPH = "https://graph.microsoft.com/v1.0";
  let bearer: string | null = null;
  const auth = async () =>
    (bearer ??= await token(
      http,
      `https://login.microsoftonline.com/${encodeURIComponent(scope.tenant)}/oauth2/v2.0/token`,
      { grant_type: "client_credentials", client_id: cred.clientId!, client_secret: cred.clientSecret!, scope: "https://graph.microsoft.com/.default" },
      "SharePoint",
    ));
  const get = async (url: string) => ok(await http(url, { headers: { Authorization: `Bearer ${await auth()}` } }), "SharePoint");
  type Item = { id: string; name: string; size?: number; cTag?: string; eTag?: string; file?: { mimeType?: string }; folder?: unknown };
  const drive = `${GRAPH}/drives/${encodeURIComponent(scope.driveId)}`;
  const childrenOf = (path: string) =>
    path ? `${drive}/root:/${path.split("/").map(encodeURIComponent).join("/")}:/children?$top=200` : `${drive}/root/children?$top=200`;
  return {
    async list(limit) {
      const out: SourceItem[] = [];
      const walk = async (path: string, depth: number) => {
        let url: string | null = childrenOf(path);
        while (url && out.length < limit) {
          const page = (await (await get(url)).json()) as { value: Item[]; "@odata.nextLink"?: string };
          for (const it of page.value) {
            const rel = cleanPath(`${path.slice(scope.path.length)}/${it.name}`);
            if (it.folder && depth < MAX_DEPTH) await walk(cleanPath(`${path}/${it.name}`), depth + 1);
            else if (it.file && out.length < limit) {
              out.push({ id: it.id, path: rel, name: it.name, size: it.size ?? 0, tag: it.cTag ?? it.eTag ?? "", contentType: it.file.mimeType || typeOf(it.name) });
            }
          }
          const next: string | undefined = page["@odata.nextLink"];
          url = next && next.startsWith(`${GRAPH}/`) ? next : null;
        }
      };
      await walk(scope.path, 0);
      return out;
    },
    async read(item) {
      // Graph answers with a redirect to a short-lived download address that carries its own authorisation.
      const res = await get(`${drive}/items/${encodeURIComponent(item.id)}/content`);
      return { body: bodyOf(res), contentType: item.contentType };
    },
  };
}

// Google Drive with an OAuth client and the refresh token of an account that can read the folder (drive.readonly).
// A Google Docs, Sheets or Slides file has no bytes of its own: it is exported as PDF.
function gdrive(scope: Extract<DriveScope, { provider: "gdrive" }>, cred: Record<string, string>, http: Http): Source {
  const API = "https://www.googleapis.com/drive/v3";
  const NATIVE = "application/vnd.google-apps.";
  let bearer: string | null = null;
  const auth = async () =>
    (bearer ??= await token(
      http,
      "https://oauth2.googleapis.com/token",
      { grant_type: "refresh_token", client_id: cred.clientId!, client_secret: cred.clientSecret!, refresh_token: cred.refreshToken! },
      "Google Drive",
    ));
  const get = async (url: string) => ok(await http(url, { headers: { Authorization: `Bearer ${await auth()}` } }), "Google Drive");
  type File = { id: string; name: string; mimeType: string; size?: string; md5Checksum?: string; modifiedTime?: string };
  return {
    async list(limit) {
      const out: SourceItem[] = [];
      const walk = async (folderId: string, path: string, depth: number) => {
        let pageToken: string | undefined;
        do {
          const q = new URLSearchParams({
            q: `'${folderId}' in parents and trashed = false`,
            fields: "nextPageToken, files(id, name, mimeType, size, md5Checksum, modifiedTime)",
            pageSize: "200",
            supportsAllDrives: "true",
            includeItemsFromAllDrives: "true",
            ...(scope.sharedDriveId ? { corpora: "drive", driveId: scope.sharedDriveId } : {}),
            ...(pageToken ? { pageToken } : {}),
          });
          const page = (await (await get(`${API}/files?${q}`)).json()) as { files: File[]; nextPageToken?: string };
          for (const f of page.files) {
            if (out.length >= limit) return;
            const rel = cleanPath(`${path}/${f.name}`);
            if (f.mimeType === `${NATIVE}folder`) {
              if (depth < MAX_DEPTH && /^[A-Za-z0-9_-]+$/.test(f.id)) await walk(f.id, rel, depth + 1);
              continue;
            }
            const native = f.mimeType.startsWith(NATIVE);
            if (native && !/(document|spreadsheet|presentation|drawing)$/.test(f.mimeType)) continue;
            out.push({
              id: f.id,
              path: native ? `${rel}.pdf` : rel,
              name: native ? `${f.name}.pdf` : f.name,
              size: Number(f.size ?? 0),
              tag: f.md5Checksum ?? f.modifiedTime ?? "",
              contentType: native ? "application/pdf" : f.mimeType || typeOf(f.name),
              ...(native ? { exported: true } : {}),
            });
          }
          pageToken = page.nextPageToken;
        } while (pageToken && out.length < limit);
      };
      await walk(scope.folderId, "", 0);
      return out;
    },
    async read(item) {
      const id = encodeURIComponent(item.id);
      const url = item.exported ? `${API}/files/${id}/export?mimeType=application%2Fpdf` : `${API}/files/${id}?alt=media&supportsAllDrives=true`;
      const res = await get(url);
      return { body: bodyOf(res), contentType: item.contentType };
    },
  };
}

// An S3 bucket, or one that speaks its API, with a key that may list and get: ListObjectsV2 and GetObject only.
function s3(scope: Extract<DriveScope, { provider: "s3" }>, cred: Record<string, string>): Source {
  const client = new S3Client({
    region: scope.region,
    endpoint: scope.endpoint ?? undefined,
    forcePathStyle: Boolean(scope.endpoint),
    credentials: { accessKeyId: cred.accessKeyId!, secretAccessKey: cred.secretAccessKey! },
  });
  const send = async <T>(p: Promise<T>): Promise<T> => {
    try {
      return await p;
    } catch (e) {
      const status = (e as { $metadata?: { httpStatusCode?: number } }).$metadata?.httpStatusCode;
      const name = (e as { name?: string }).name ?? "";
      if (status === 401 || status === 403 || /AccessDenied|InvalidAccessKeyId|SignatureDoesNotMatch/.test(name)) throw new SignInError(`S3 refused the credential (${status ?? name})`);
      throw new Error(`S3 answered ${status ?? (name || "an error")}`);
    }
  };
  return {
    async list(limit) {
      const out: SourceItem[] = [];
      let token: string | undefined;
      do {
        const page = await send(client.send(new ListObjectsV2Command({ Bucket: scope.bucket, Prefix: scope.prefix || undefined, ContinuationToken: token, MaxKeys: 1000 })));
        for (const o of page.Contents ?? []) {
          if (!o.Key || o.Key.endsWith("/") || out.length >= limit) continue;
          const path = cleanPath(o.Key.slice(scope.prefix.length));
          const name = path.split("/").pop() || o.Key;
          out.push({ id: o.Key, path, name, size: o.Size ?? 0, tag: (o.ETag ?? "").replace(/"/g, ""), contentType: typeOf(name) });
        }
        token = page.IsTruncated ? page.NextContinuationToken : undefined;
      } while (token && out.length < limit);
      return out;
    },
    async read(item) {
      const out = await send(client.send(new GetObjectCommand({ Bucket: scope.bucket, Key: item.id })));
      if (!out.Body) throw new Error("S3 sent no content");
      return { body: out.Body as unknown as AsyncIterable<Uint8Array>, contentType: out.ContentType && out.ContentType !== "binary/octet-stream" ? out.ContentType : item.contentType };
    },
  };
}

export function sourceFor(scope: DriveScope, cred: Record<string, string>, http: Http = fetch): Source {
  if (scope.provider === "sharepoint") return sharepoint(scope, cred, http);
  if (scope.provider === "gdrive") return gdrive(scope, cred, http);
  return s3(scope, cred);
}
