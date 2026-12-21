// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, within } from "@testing-library/react";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SafeMarkdown } from "@/components/data/markdown";
import { queryKeys } from "@/lib/queries";
import { renderVi } from "@/test/render";

import { type DocsDocument, type DocsFolderPage, docsKeys } from "./api";
import { DocumentPage } from "./document-page";
import { DocumentsPage } from "./documents-page";
import {
  docsViewSearch,
  folderCrumbs,
  folderOf,
  imageKey,
  imageResolver,
  parseDocsView,
  shownImages,
  slugOf,
  uploadName,
  versionParam,
} from "./model";

const address = vi.hoisted(() => ({ search: new URLSearchParams() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/p/demo/x/docs/documents/guide",
  useSearchParams: () => address.search,
}));

const PROJECT = "demo";
const SHA = "a".repeat(64);
const URL_OF_BOARD = `/v1/x/docs/demo/documents/guide/images/${SHA}`;
const BODY = '## 1. Vào hub\n\n![Trang Tasks](shots/board.png "Apps > Tasks")\n\n![Ngoài](https://example.org/x.png)\n';

function documentOf(shownNumber = 2): DocsDocument {
  const version = (number: number) => ({
    number,
    title: "Hướng dẫn",
    summary: number === 1 ? "bản đầu" : "",
    author: "alice",
    created_at: `2026-10-2${number}T03:00:00Z`,
    format: "markdown" as const,
  });
  return {
    slug: "guide",
    title: "Hướng dẫn",
    latest_version: 2,
    label: { level: "customer" },
    created_by: "alice",
    created_at: "2026-10-21T03:00:00Z",
    updated_by: "alice",
    updated_at: "2026-10-22T03:00:00Z",
    format: "markdown",
    versions: [version(2), version(1)],
    shown: {
      ...version(shownNumber),
      body: BODY,
      images: [{ name: "shots/board.png", sha256: SHA, media_type: "image/png", size: 10, url: URL_OF_BOARD }],
    },
  };
}

function seeded(role: "reader" | "writer", shownNumber: number | null = null) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(docsKeys.version(PROJECT, "guide", shownNumber), documentOf(shownNumber ?? 2));
  client.setQueryData(queryKeys.whoami, {
    login: "bao",
    admin: false,
    token: { kind: "web", scopes: [], expires_at: null },
    grants: [{ project: PROJECT, role, max_level: "customer" }],
  });
  return client;
}

function withClient(ui: ReactElement, client: QueryClient) {
  return renderVi(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("no API in unit tests"))));
});
afterEach(() => vi.unstubAllGlobals());

describe("the rules of the Docs pages", () => {
  it("finds an image a version holds by the source the Markdown gives it, and nothing else", () => {
    const resolve = imageResolver([{ name: "shots/board.png", url: URL_OF_BOARD }]);
    expect(resolve("shots/board.png")).toBe(URL_OF_BOARD);
    expect(resolve("./shots/board.png")).toBe(URL_OF_BOARD);
    expect(resolve("shots/board%2Epng")).toBe(URL_OF_BOARD);
    expect(resolve("https://example.org/shots/board.png")).toBeNull();
    expect(resolve("/shots/board.png")).toBeNull();
    expect(resolve("shots/other.png")).toBeNull();
    expect(imageKey("%E0%A4%A")).toBeNull();
  });

  it("keeps the images the Markdown shows, once each, in order", () => {
    const known = new Set(["images/a.png", "images/b.png", "images/c.png"]);
    const body = "![b](images/b.png)\n![a](<./images/a.png>)\n![b again](images/b.png \"t\")\n![x](images/x.png)";
    expect(shownImages(body, known)).toEqual(["images/b.png", "images/a.png"]);
  });

  it("names an upload under images/, cleaned and unique", () => {
    expect(uploadName("Ảnh board 1.png", new Set())).toBe("images/nh-board-1.png");
    expect(uploadName("board.png", new Set(["images/board.png"]))).toBe("images/board-2.png");
    expect(uploadName("...", new Set())).toBe("images/image");
  });

  it("reads a folder, a search and a page from the address and writes them back", () => {
    expect(folderOf("  QA rounds / 2026-12 /")).toBe("QA rounds/2026-12");
    expect(folderOf(null)).toBe("");
    const view = parseDocsView(new URLSearchParams("folder=QA%20rounds&q=%20v%C3%B2ng%20&archived=1&cursor=abc"));
    expect(view).toEqual({ folder: "QA rounds", q: "vòng", archived: true, cursor: "abc" });
    expect(docsViewSearch({ ...view, archived: false })).toEqual({ folder: "QA rounds", q: "vòng", archived: "", cursor: "abc" });
    expect(folderCrumbs("QA rounds/2026-12")).toEqual([
      { name: "QA rounds", path: "QA rounds" },
      { name: "2026-12", path: "QA rounds/2026-12" },
    ]);
    expect(folderCrumbs("")).toEqual([]);
  });

  it("makes a slug of a Vietnamese title and reads a version from the address", () => {
    expect(slugOf("Hướng dẫn điều phối việc của nhóm")).toBe("huong-dan-dieu-phoi-viec-cua-nhom");
    expect(versionParam("3")).toBe(3);
    expect(versionParam(["2", "5"])).toBe(2);
    for (const bad of [undefined, "", "0", "-1", "1.5", "x"]) expect(versionParam(bad)).toBeNull();
  });
});

describe("SafeMarkdown with images", () => {
  it("shows an image the page holds with its caption, and leaves every other a placeholder", () => {
    const resolve = imageResolver([{ name: "shots/board.png", url: URL_OF_BOARD }]);
    renderVi(<SafeMarkdown images={resolve} variant="page">{BODY}</SafeMarkdown>);
    const image = screen.getByRole("img", { name: "Trang Tasks" });
    expect(image).toHaveAttribute("src", URL_OF_BOARD);
    expect(within(screen.getByTestId("markdown-image")).getByText("Apps > Tasks")).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "Ngoài" })).toBeNull();
    expect(screen.getByText("Hình: Ngoài")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "1. Vào hub" })).toBeInTheDocument();
  });

  it("loads no image without a resolver, as memories and chats render", () => {
    renderVi(<SafeMarkdown>{BODY}</SafeMarkdown>);
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.getByRole("heading", { level: 4, name: "1. Vào hub" })).toBeInTheDocument();
  });
});

describe("DocumentPage", () => {
  it("draws the latest version with its images, and Edit for a writer", () => {
    withClient(<DocumentPage project={PROJECT} slug="guide" version={null} initialError={null} />, seeded("writer"));
    expect(screen.getByRole("heading", { level: 1, name: "Hướng dẫn" })).toBeInTheDocument();
    expect(screen.getByTestId("docs-document-head")).toHaveTextContent("Version 2 trên 2, alice lưu");
    expect(screen.getByRole("img", { name: "Trang Tasks" })).toHaveAttribute("src", URL_OF_BOARD);
    expect(screen.getByTestId("docs-edit")).toHaveAttribute("href", "/p/demo/x/docs/documents/guide/edit");
    expect(screen.queryByTestId("docs-older-version")).toBeNull();
  });

  it("draws an HTML version as its page in a sandboxed frame, never with the hub's origin", () => {
    const client = seeded("reader");
    const doc = documentOf();
    const page = "/v1/x/docs/demo/documents/guide/page?version=2";
    client.setQueryData(docsKeys.version(PROJECT, "guide", null), {
      ...doc,
      format: "html",
      shown: { ...doc.shown, format: "html", body: "<h1>Board</h1>", images: [], page_url: page },
    });
    withClient(<DocumentPage project={PROJECT} slug="guide" version={null} initialError={null} />, client);
    const frame = screen.getByTestId("docs-page-frame");
    expect(frame).toHaveAttribute("src", page);
    expect(frame).toHaveAttribute("sandbox", "allow-scripts allow-popups allow-popups-to-escape-sandbox");
    expect(frame.getAttribute("sandbox")).not.toContain("allow-same-origin");
    expect(frame).toHaveAttribute("title", "Trang: Hướng dẫn");
    expect(screen.getByTestId("docs-page-open")).toHaveAttribute("href", page);
    expect(screen.queryByTestId("docs-markdown")).toBeNull();
  });

  it("says when a reader reads an older version, with no Edit", () => {
    withClient(<DocumentPage project={PROJECT} slug="guide" version={1} initialError={null} />, seeded("reader", 1));
    expect(screen.getByTestId("docs-older-version")).toHaveTextContent("Bạn đang đọc version 1; bản mới nhất là version 2.");
    expect(screen.queryByTestId("docs-edit")).toBeNull();
  });
});

function summaryOf(slug: string, folder: string | null): DocsFolderPage["documents"][number] {
  return {
    slug,
    title: `Vòng QA ${slug}`,
    latest_version: 1,
    label: { level: "internal" },
    created_by: "qa",
    created_at: "2026-12-20T03:00:00Z",
    updated_by: "qa",
    updated_at: "2026-12-20T03:00:00Z",
    format: "markdown",
    folder,
  };
}

function folderClient(view: { folder: string }, page: DocsFolderPage) {
  const client = seeded("writer");
  client.setQueryData(docsKeys.folder(PROJECT, { folder: view.folder, q: "", archived: false, cursor: "" }), page);
  return client;
}

describe("DocumentsPage", () => {
  afterEach(() => {
    address.search = new URLSearchParams();
  });

  it("lists the folders of the top with their counts before its own documents", () => {
    const page: DocsFolderPage = {
      folder: "",
      folders: [{ path: "QA rounds", name: "QA rounds", documents: 3163, updated_at: "2026-12-20T03:00:00Z" }],
      documents: [summaryOf("promote-guide", null)],
      total: 1,
      next_cursor: null,
    };
    withClient(<DocumentsPage project={PROJECT} title="Docs" initialError={null} />, folderClient({ folder: "" }, page));
    const folder = screen.getByRole("link", { name: "QA rounds" });
    expect(folder).toHaveAttribute("href", "/p/demo/x/docs/documents?folder=QA+rounds");
    expect(screen.getByText("3.163 tài liệu")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Vòng QA promote-guide" })).toHaveAttribute("href", "/p/demo/x/docs/documents/promote-guide");
    expect(screen.queryByTestId("docs-folder-trail")).toBeNull();
    expect(screen.queryByTestId("pager")).toBeNull();
  });

  it("opens a folder with its trail, its total and the next page", () => {
    address.search = new URLSearchParams("folder=QA rounds");
    const page: DocsFolderPage = {
      folder: "QA rounds",
      folders: [],
      documents: [summaryOf("agent-qa-round-1500", "QA rounds"), summaryOf("agent-qa-round-1499", "QA rounds")],
      total: 3163,
      next_cursor: "next",
    };
    withClient(<DocumentsPage project={PROJECT} title="Docs" initialError={null} />, folderClient({ folder: "QA rounds" }, page));
    expect(screen.getByRole("heading", { level: 1, name: "QA rounds" })).toBeInTheDocument();
    expect(within(screen.getByTestId("docs-folder-trail")).getByRole("link", { name: "Docs" })).toHaveAttribute(
      "href",
      "/p/demo/x/docs/documents",
    );
    expect(screen.getByTestId("docs-documents-total")).toHaveTextContent("3.163 tài liệu");
    expect(screen.getByTestId("pager-next")).not.toHaveAttribute("aria-disabled");
    expect(screen.getByTestId("docs-new")).toHaveAttribute("href", "/p/demo/x/docs/new?folder=QA+rounds");
  });
});
