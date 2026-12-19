// @vitest-environment jsdom
import { QueryClientProvider } from "@tanstack/react-query";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ApiErrorInfo } from "@/lib/api/errors";
import { kgKeys, NODE_PAGE_GROUPING } from "@/lib/kg/queries";
import type { GraphNode, GraphShape, KgBuild, KgNode, Neighbourhood, SourceRead } from "@/lib/kg/types";
import { makeQueryClient } from "@/lib/query-client";
import { renderVi } from "@/test/render";

import { BuildStatusBadge } from "./badges";
import { BuildFigures, buildRecord, median } from "./build-figures";
import { BuildActivity } from "./build-activity";
import { BuildHistory, latestSucceeded } from "./build-status";
import { GraphInUse } from "./graph-in-use";
import { GraphShapeSection } from "./graph-shape";
import { KgNodePage } from "./kg-node-page";
import { KgBuildsPage } from "./kg-builds";
import { NeighbourhoodSection } from "./neighbourhood";
import { NodeFacts } from "./node-details";
import { SourceCommits } from "./source-commits";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/p/demo/kg",
  useSearchParams: () => new URLSearchParams(),
}));

const label = { level: "internal", location: "any", integrity: "U" };
const node = (id: string, hop: number, name: string, kind = "Section", degree = 1): GraphNode => ({
  id,
  kind,
  name,
  status: "parsed",
  conf: 1,
  label,
  props: {},
  aliases: [],
  hop,
  hub: false,
  degree,
});

const VIEW: Neighbourhood = {
  graph: { build_id: 7, content_hash: "sha256:" + "a".repeat(64), nodes: 4, edges: 3, finished_at: "2026-10-04T10:00:00Z", latest: true },
  focus: "requirement:KB-01",
  hops: 2,
  limit: 150,
  group: 5,
  nodes: [
    node("requirement:KB-01", 0, "KB-01", "Requirement"),
    node("docs:doc:runbook#cài-đặt", 1, "Cài đặt"),
    node("docs:doc:runbook#sổ-tay", 1, "Sổ tay vận hành"),
    node("docs:doc:runbook", 2, "runbook", "Document"),
  ],
  edges: [
    { id: "e1", src: "docs:doc:runbook#cài-đặt", rel: "mentions", dst: "requirement:KB-01", status: "parsed" },
    { id: "e2", src: "docs:doc:runbook#sổ-tay", rel: "mentions", dst: "requirement:KB-01", status: "parsed" },
    { id: "e3", src: "docs:doc:runbook#cài-đặt", rel: "part_of", dst: "docs:doc:runbook", status: "parsed" },
  ],
  groups: [
    {
      key: "in:mentions:Section",
      rel: "mentions",
      direction: "in",
      kind: "Section",
      total: 2,
      shown: ["docs:doc:runbook#cài-đặt", "docs:doc:runbook#sổ-tay"],
    },
  ],
  neighbours: 2,
  left_out: 0,
  truncated: false,
};

function withQueries(ui: ReactElement, seed: (client: ReturnType<typeof makeQueryClient>) => void = () => {}) {
  const client = makeQueryClient();
  seed(client);
  return renderVi(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

const failure = (status: number): ApiErrorInfo => ({
  status,
  code: status === 403 ? "forbidden" : status === 404 ? "not_found" : "unavailable",
  message: "from the API",
  requestId: "rid-77",
});

function narrowScreen(matches: boolean) {
  window.matchMedia = ((query: string) => ({
    matches,
    media: query,
    onchange: null,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => false,
  })) as typeof window.matchMedia;
}

beforeEach(() => narrowScreen(true));

describe("build status", () => {
  it("tells every state by an icon and a word, not by colour alone", () => {
    const words = { queued: "Đang chờ", running: "Đang chạy", succeeded: "Thành công", failed: "Thất bại" } as const;
    for (const [status, word] of Object.entries(words)) {
      const { unmount } = renderVi(<BuildStatusBadge status={status as keyof typeof words} />);
      const badge = screen.getByTestId("build-status");
      expect(badge).toHaveTextContent(word);
      expect(badge).toHaveAttribute("data-status", status);
      expect(badge.querySelector("svg")).not.toBeNull();
      unmount();
    }
  });

  const succeeded = (id: number, overrides: Partial<KgBuild> = {}): KgBuild => ({
    id,
    status: "succeeded",
    job_id: id,
    requested_by: null,
    config_digest: null,
    runs: 2,
    graph_kept: true,
    artifact_sha256: "cd".repeat(32),
    artifact_size: 20480,
    artifact_reused_from: null,
    artifact_pruned_at: null,
    content_hash: "sha256:" + "ab".repeat(32),
    nodes: 12,
    edges: 30,
    error: null,
    queued_at: "2026-10-04T10:00:00Z",
    started_at: "2026-10-04T10:00:03Z",
    finished_at: "2026-10-04T10:00:13Z",
    ...overrides,
  });

  it("puts the newest build first when it failed, with its error and the graph the pages still read", () => {
    const failed: KgBuild = {
      ...succeeded(9),
      status: "failed",
      requested_by: "alice",
      artifact_sha256: null,
      artifact_size: null,
      content_hash: null,
      nodes: null,
      edges: null,
      error: "the build reported 1 error(s): source docs is missing",
    };
    renderVi(<BuildActivity builds={[failed, succeeded(8)]} now={null} />);
    const banner = screen.getByTestId("kg-activity");
    expect(banner).toHaveAttribute("data-status", "failed");
    expect(within(banner).getByTestId("build-status")).toHaveTextContent("Thất bại");
    expect(screen.getByTestId("build-error")).toHaveTextContent("source docs is missing");
    expect(banner).toHaveTextContent("Các trang vẫn đọc build #8.");
  });

  it("says how long the build in flight has run and waited, and stays silent once the newest succeeded", () => {
    const running: KgBuild = { ...succeeded(11), status: "running", finished_at: null, content_hash: null };
    const waiting: KgBuild = { ...succeeded(12), status: "queued", started_at: null, finished_at: null };
    const now = Date.parse("2026-10-04T10:01:03Z");
    const { unmount } = renderVi(<BuildActivity builds={[waiting, running, succeeded(10)]} now={now} />);
    const banner = screen.getByTestId("kg-activity");
    expect(banner).toHaveAttribute("data-build-id", "11");
    expect(banner).toHaveTextContent("Đã chạy 1 phút 0 giây, sau 3 giây trong hàng đợi.");
    expect(banner).toHaveTextContent("Còn 1 build chờ sau nó.");
    unmount();
    renderVi(<BuildActivity builds={[succeeded(10)]} now={null} />);
    expect(screen.queryByTestId("kg-activity")).toBeNull();
  });

  it("says whose artifact the graph in use points at, and when the retention deleted it", () => {
    const { unmount } = renderVi(<GraphInUse graph={succeeded(12, { artifact_reused_from: 10 })} />);
    const reused = screen.getByTestId("build-artifact");
    expect(reused).toHaveAttribute("data-state", "reused");
    expect(reused).toHaveTextContent("Dùng lại tệp của build #10");
    expect(screen.getByTitle("cd".repeat(32))).toHaveTextContent("cdcdcdcdcdcd…");
    expect(screen.getByTestId("graph-time")).toHaveTextContent("Chạy 10 giây, sau 3 giây trong hàng đợi");
    unmount();

    const pruned = succeeded(9, { artifact_sha256: null, artifact_pruned_at: "2026-10-05T03:31:00Z" });
    const { unmount: again } = renderVi(<GraphInUse graph={pruned} />);
    const note = screen.getByTestId("build-artifact");
    expect(note).toHaveAttribute("data-state", "pruned");
    expect(note).toHaveTextContent("Đã xoá");
    expect(note.querySelector("time")).toHaveAttribute("dateTime", "2026-10-05T03:31:00Z");
    expect(screen.getByTestId("graph-content-hash")).toHaveTextContent("sha256:" + "ab".repeat(32));
    again();

    renderVi(<GraphInUse graph={undefined} />);
    expect(screen.getByTestId("kg-graph-in-use")).toHaveTextContent("Chưa có");
    expect(screen.queryByTestId("graph-content-hash")).toBeNull();
  });

  it("reads the newest build whose graph the tables hold, and the history shows every artifact's state", () => {
    const builds = [
      succeeded(15, { graph_kept: false }),
      succeeded(14, { artifact_sha256: null, artifact_size: null }),
      succeeded(13, { artifact_reused_from: 11 }),
      succeeded(12, { artifact_sha256: null, artifact_pruned_at: "2026-10-05T03:31:00Z" }),
      succeeded(11),
      { ...succeeded(10), status: "failed" as const, graph_kept: false, artifact_sha256: null, error: "boom" },
    ];
    expect(latestSucceeded(builds)?.id).toBe(14);
    expect(latestSucceeded(builds.slice(2, 4))?.id).toBe(13);
    renderVi(<BuildHistory builds={builds} now={null} />);
    const states = screen.getAllByTestId("build-artifact").map((cell) => cell.getAttribute("data-state"));
    expect(states).toEqual(["own", "none", "reused", "pruned", "own", "none"]);
  });
});

describe("knowledge graph pages", () => {
  it("shows the server error with its request id and a retry on a 5xx", () => {
    withQueries(<KgBuildsPage project="demo" errors={{ builds: failure(503), graph: null }} />);
    expect(screen.getByRole("heading", { level: 1, name: "Đồ thị tri thức" })).toBeInTheDocument();
    expect(screen.getByTestId("state-error")).toHaveTextContent("rid-77");
    expect(screen.getByRole("button", { name: "Thử lại" })).toBeInTheDocument();
  });

  it("shows the no-access state on a 403 and the not-found state on a 404", () => {
    const { unmount } = withQueries(
      <KgBuildsPage project="demo" errors={{ builds: failure(403), graph: null }} />,
    );
    expect(screen.getByTestId("state-forbidden")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
    unmount();
    withQueries(<KgBuildsPage project="demo" errors={{ builds: failure(404), graph: null }} />);
    expect(screen.getByTestId("state-not-found")).toHaveTextContent("Không tìm thấy dự án demo");
  });

  it("says a node it cannot show is not found, hidden and missing alike", () => {
    withQueries(<KgNodePage project="demo" id="deals:doc:acme" hops={2} errors={{ node: failure(404), neighbourhood: null }} />);
    expect(screen.getByTestId("state-not-found")).toHaveTextContent("Không tìm thấy node");
    expect(screen.getByTestId("state-not-found")).toHaveTextContent("deals:doc:acme");
  });
});

describe("commits read", () => {
  const sha = "4f1c2e7a9b3d5f60718293a4b5c6d7e8f9012345";
  const read = (source: string, overrides: Partial<SourceRead> = {}): SourceRead => ({
    source,
    commit: sha,
    ref: "origin/main",
    base: "origin/main",
    behind: 0,
    url: `https://github.com/acme/${source}/commit/${sha}`,
    ...overrides,
  });

  it("names each source's commit and marks only a source behind its remote's default branch", () => {
    renderVi(
      <SourceCommits
        sources={[
          read("app", { ref: "HEAD", behind: 254 }),
          read("docs"),
          read("deals", { base: null, behind: null, url: null, ref: null }),
        ]}
      />,
    );
    const rows = screen.getAllByTestId("source-commit");
    expect(rows.map((row) => row.getAttribute("data-source"))).toEqual(["app", "docs", "deals"]);
    const [app, docs, deals] = rows;
    expect(within(app).getByTestId("source-commit-sha")).toHaveTextContent("4f1c2e7");
    expect(within(app).getByRole("link", { name: "Mở commit 4f1c2e7 (mở trong tab mới)" })).toHaveAttribute(
      "href",
      `https://github.com/acme/app/commit/${sha}`,
    );
    expect(within(app).getByText("của HEAD")).toBeInTheDocument();
    expect(within(app).getByTestId("source-behind")).toHaveTextContent("chậm origin/main 254 commit");
    expect(within(app).getByTestId("source-behind")).toHaveAttribute("data-behind", "254");
    expect(within(docs).getByTestId("source-behind")).toHaveTextContent("khớp với origin/main");
    expect(within(deals).queryByRole("link")).toBeNull();
    expect(within(deals).getByText("của HEAD")).toBeInTheDocument();
    expect(within(deals).getByText("không có nhánh remote để so")).toBeInTheDocument();
  });

  it("shows nothing when no source read a commit", () => {
    renderVi(<SourceCommits sources={[]} />);
    expect(screen.queryByTestId("kg-commits")).toBeNull();
  });
});

describe("neighbourhood", () => {
  const seed = (view: Neighbourhood) => (client: ReturnType<typeof makeQueryClient>) =>
    client.setQueryData(kgKeys.neighbourhood("demo", view.focus, 2, NODE_PAGE_GROUPING), view);

  it("shows the table alone on a narrow screen, and the table follows the selection", async () => {
    withQueries(<NeighbourhoodSection project="demo" id={VIEW.focus} hops={2} initialError={null} />, seed(VIEW));
    expect(screen.queryByTestId("kg-canvas")).toBeNull();
    expect(screen.getByText("Màn hình hẹp: đồ thị được thay bằng bảng hàng xóm.")).toBeInTheDocument();
    const table = screen.getByTestId("kg-neighbours");
    expect(table).toHaveAttribute("data-selected", VIEW.focus);
    expect(within(table).getAllByTestId("neighbour-row").map((row) => row.getAttribute("data-node-id"))).toEqual([
      "docs:doc:runbook#cài-đặt",
      "docs:doc:runbook#sổ-tay",
    ]);

    await userEvent.click(screen.getByRole("button", { name: "Chọn Cài đặt trong đồ thị" }));
    expect(screen.getByTestId("kg-neighbours")).toHaveAttribute("data-selected", "docs:doc:runbook#cài-đặt");
    expect(screen.getByRole("heading", { name: "Hàng xóm của Cài đặt" })).toBeInTheDocument();
    expect(screen.getAllByTestId("neighbour-row").map((row) => row.getAttribute("data-direction"))).toEqual(["out", "out"]);
    expect(screen.getByTestId("kg-selection-announcement")).toHaveTextContent("Đang chọn Cài đặt (Section), 2 cạnh");

    await userEvent.click(screen.getByRole("button", { name: "Về node đang xem" }));
    expect(screen.getByTestId("kg-neighbours")).toHaveAttribute("data-selected", VIEW.focus);
  });

  it("says when the graph was cut and how many nodes it left out", () => {
    const cut = { ...VIEW, truncated: true, left_out: 12, neighbours: 160 };
    withQueries(<NeighbourhoodSection project="demo" id={VIEW.focus} hops={2} initialError={null} />, seed(cut));
    const alert = screen.getByTestId("kg-truncated");
    expect(alert).toHaveTextContent("Đã cắt: đồ thị vẽ 4 node, giới hạn là 150");
    expect(alert).toHaveTextContent("Còn 12 node trong tầm với không được vẽ.");
    expect(within(alert).getByRole("link", { name: "Quan hệ theo loại cạnh" })).toHaveAttribute("href", "#kg-relations");
  });

  it("offers 1 and 2 steps as links that keep the node", () => {
    withQueries(<NeighbourhoodSection project="demo" id={VIEW.focus} hops={2} initialError={null} />, seed(VIEW));
    const hops = screen.getByTestId("kg-hops");
    expect(within(hops).getByRole("link", { name: "2 bước" })).toHaveAttribute("aria-current", "true");
    expect(within(hops).getByRole("link", { name: "1 bước" })).toHaveAttribute(
      "href",
      "/p/demo/kg/node?id=requirement%3AKB-01&hops=1",
    );
  });

  it("shows the most connected of each group first, says how many it holds back, and opens the group on a click", async () => {
    const hub = (i: number) => `docs:doc:hub#${i}`;
    const many: Neighbourhood = {
      ...VIEW,
      nodes: [
        ...VIEW.nodes,
        ...[1, 2, 3, 4, 5].map((i) => node(hub(i), 1, `Mục ${i}`, "Section", 10 - i)),
      ],
      edges: [
        ...VIEW.edges,
        ...[1, 2, 3, 4, 5].map((i) => ({ id: `h${i}`, src: VIEW.focus, rel: "defines", dst: hub(i), status: "parsed" })),
      ],
      groups: [
        { key: "out:defines:Section", rel: "defines", direction: "out", kind: "Section", total: 8, shown: [1, 2, 3, 4, 5].map(hub) },
        ...VIEW.groups,
      ],
      neighbours: 10,
    };
    const opened: Neighbourhood = {
      ...many,
      nodes: [...many.nodes, ...[6, 7, 8].map((i) => node(hub(i), 1, `Mục ${i}`, "Section", 10 - i))],
      edges: [
        ...many.edges,
        ...[6, 7, 8].map((i) => ({ id: `h${i}`, src: VIEW.focus, rel: "defines", dst: hub(i), status: "parsed" })),
      ],
      groups: [{ ...many.groups[0], shown: [1, 2, 3, 4, 5, 6, 7, 8].map(hub) }, ...VIEW.groups],
    };
    withQueries(<NeighbourhoodSection project="demo" id={VIEW.focus} hops={2} initialError={null} />, (client) => {
      client.setQueryData(kgKeys.neighbourhood("demo", VIEW.focus, 2, NODE_PAGE_GROUPING), many);
      client.setQueryData(
        kgKeys.neighbourhood("demo", VIEW.focus, 2, { ...NODE_PAGE_GROUPING, open: ["out:defines:Section"] }),
        opened,
      );
    });
    const groups = screen.getAllByTestId("neighbour-group");
    expect(groups.map((group) => [group.getAttribute("data-key"), group.getAttribute("data-hidden")])).toEqual([
      ["out:defines:Section", "3"],
      ["in:mentions:Section", "0"],
    ]);
    expect(within(groups[0]).getByText("5 trên 8")).toBeInTheDocument();
    expect(within(groups[0]).getAllByTestId("neighbour-row").map((row) => row.getAttribute("data-node-id"))).toEqual(
      [1, 2, 3, 4, 5].map(hub),
    );
    expect(within(groups[1]).queryByTestId("neighbour-group-more")).toBeNull();

    await userEvent.click(within(groups[0]).getByRole("button", { name: "Hiện thêm 3 (defines, Section)" }));
    const whole = screen.getAllByTestId("neighbour-group")[0];
    expect(whole).toHaveAttribute("data-hidden", "0");
    expect(within(whole).getAllByTestId("neighbour-row")).toHaveLength(8);
    expect(within(whole).getByText("8 trên 8")).toBeInTheDocument();
  });
});

describe("knowledge graph overview", () => {
  const hidden: KgBuild = {
    id: 21,
    status: "succeeded",
    job_id: 3,
    requested_by: null,
    config_digest: null,
    runs: 1,
    graph_kept: true,
    artifact_sha256: "b".repeat(64),
    artifact_size: 10,
    artifact_reused_from: null,
    artifact_pruned_at: null,
    content_hash: "sha256:" + "c".repeat(64),
    nodes: null,
    edges: null,
    error: null,
    queued_at: "2026-10-04T10:00:00Z",
    started_at: "2026-10-04T10:00:03Z",
    finished_at: "2026-10-04T10:01:00Z",
  };
  it("sizes a graph that hides its totals by what the reader can read, and the build's totals otherwise", () => {
    const visible = { ...VIEW.graph, build_id: 21, nodes: 42, edges: 17 };
    const { unmount } = renderVi(<BuildFigures builds={[hidden]} visible={visible} />);
    expect(screen.getByTestId("summary-nodes")).toHaveTextContent("42");
    expect(screen.getByTestId("summary-edges")).toHaveTextContent("17");
    expect(screen.getByTestId("summary-edges")).toHaveTextContent("trong phần bạn đọc được");
    unmount();

    const { unmount: again } = renderVi(<BuildFigures builds={[hidden]} visible={null} />);
    expect(screen.getByTestId("summary-nodes-value")).toHaveTextContent("-");
    again();

    renderVi(<BuildFigures builds={[{ ...hidden, nodes: 900, edges: 1200 }]} visible={visible} />);
    expect(screen.getByTestId("summary-nodes-value")).toHaveTextContent("900");
    expect(screen.getByTestId("summary-edges-value")).toHaveTextContent("1.200");
    expect(screen.getByTestId("summary-edges")).not.toHaveTextContent("bạn đọc được");
  });

  it("counts the latest builds that succeeded, in attention when most failed, and their typical run", () => {
    const failed = (id: number): KgBuild => ({ ...hidden, id, status: "failed", artifact_sha256: null, error: "stopped" });
    const slow = { ...hidden, id: 4, started_at: "2026-10-04T10:00:00Z", finished_at: "2026-10-04T10:03:00Z" };
    const builds = [failed(6), failed(5), slow, hidden, { ...hidden, id: 2, status: "running" as const, finished_at: null }];
    const record = buildRecord(builds);
    expect(record).toMatchObject({ finished: 4, succeeded: 2, failed: 2 });
    expect(record.runs).toEqual([57_000, 180_000]);
    expect(median(record.runs)).toBe(118_500);
    expect(median([])).toBeNull();

    const { unmount } = renderVi(<BuildFigures builds={builds} visible={null} />);
    const cell = screen.getByTestId("summary-succeeded-value");
    expect(cell).toHaveTextContent("2trên 4");
    expect(cell).not.toHaveClass("text-attention");
    expect(screen.getByTestId("summary-build-time-value")).toHaveTextContent("1 phút 58 giây");
    unmount();
    renderVi(<BuildFigures builds={[failed(7), ...builds]} visible={null} />);
    expect(screen.getByTestId("summary-succeeded-value")).toHaveClass("text-attention");
  });

  it("lists the graph's shape, the most used kinds and edge type first", () => {
    const shape: GraphShape = {
      graph: VIEW.graph,
      shape: [
        { src_kind: "Section", rel: "part_of", dst_kind: "Document", count: 3 },
        { src_kind: "Section", rel: "mentions", dst_kind: "Requirement", count: 11 },
      ],
    };
    withQueries(<GraphShapeSection project="demo" />, (client) => client.setQueryData(kgKeys.shape("demo"), shape));
    expect(screen.getByRole("heading", { name: "Hình dạng đồ thị" })).toBeInTheDocument();
    const table = screen.getByTestId("kg-shape-table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((row) => within(row).getAllByRole("cell").map((cell) => cell.textContent))).toEqual([
      ["Section", "mentions", "Requirement", "11"],
      ["Section", "part_of", "Document", "3"],
    ]);
  });

  it("says when the reader can read no edge, and when there is no graph", () => {
    const { unmount } = withQueries(<GraphShapeSection project="demo" />, (client) =>
      client.setQueryData(kgKeys.shape("demo"), { graph: VIEW.graph, shape: [] }),
    );
    expect(screen.getByTestId("kg-shape-empty")).toBeInTheDocument();
    unmount();
    withQueries(<GraphShapeSection project="demo" />, (client) =>
      client.setQueryData(kgKeys.shape("demo"), { graph: null, shape: [] }),
    );
    expect(screen.queryByTestId("kg-shape-table")).toBeNull();
  });
});

describe("document node details", () => {
  const docNode = (props: Record<string, unknown>, kind = "Document"): KgNode => ({
    id: "plugin.docs:document:acme",
    kind,
    name: "Acme",
    status: "parsed",
    conf: 1,
    label,
    props: { source: "plugin.docs", uri: "https://lumenops.example/p/demo/x/docs/documents/acme", document: "acme", version: 3, ...props },
    aliases: [],
  });
  const indexedLink = (node: KgNode) => {
    withQueries(<NodeFacts project="demo" node={node} evidence={[]} />);
    return screen.queryByTestId("node-indexed-version");
  };

  it("links the indexed version next to the latest uri of a plugin.docs Document", () => {
    expect(indexedLink(docNode({}))).toHaveAttribute("href", expect.stringMatching(/\/documents\/acme\?v=3$/));
    expect(screen.getByTestId("node-uri")).toHaveAttribute("href", "https://lumenops.example/p/demo/x/docs/documents/acme");
  });

  it("links an old version the same way", () => {
    expect(indexedLink(docNode({ version: 1 }))).toHaveAttribute("href", expect.stringMatching(/\/documents\/acme\?v=1$/));
  });

  it.each([1, 999999999])("links version %s, inside the range the Docs page reads", (version) => {
    expect(indexedLink(docNode({ version }))).toHaveAttribute("href", expect.stringMatching(new RegExp(`\\?v=${version}$`)));
  });

  it.each(["a", "guide-2", "a".repeat(100)])("links the slug %s the Docs page accepts", (document) => {
    expect(indexedLink(docNode({ document }))).toHaveAttribute("href", expect.stringContaining(`/documents/${document}?v=3`));
  });

  it("falls back to the source of the evidence when the node has no source prop", () => {
    const node = { ...docNode({}), props: { document: "acme", version: 3 } };
    withQueries(<NodeFacts project="demo" node={node} evidence={[{ item: node.id, anchor: null, source: "plugin.docs", rev: null, span: null, uri: null }]} />);
    expect(screen.getByTestId("node-indexed-version")).toBeInTheDocument();
  });

  it.each([
    ["another kind", docNode({}, "Section")],
    ["another source", docNode({ source: "repo.code" })],
    ["a missing version", docNode({ version: undefined })],
    ["version 0", docNode({ version: 0 })],
    ["a negative version", docNode({ version: -2 })],
    ["a fractional version", docNode({ version: 1.5 })],
    ["a version as text", docNode({ version: "3" })],
    ["version 1000000000", docNode({ version: 1000000000 })],
    ["the largest safe integer", docNode({ version: Number.MAX_SAFE_INTEGER })],
    ["a slug of 101 characters", docNode({ document: "a".repeat(101) })],
    ["an uppercase slug", docNode({ document: "Guide" })],
    ["a slug with a leading hyphen", docNode({ document: "-a" })],
    ["a slug with spaces", docNode({ document: "with spaces" })],
    ["a missing slug", docNode({ document: undefined })],
    ["an empty slug", docNode({ document: "" })],
  ])("gives no indexed link for %s", (_, node) => {
    expect(indexedLink(node)).toBeNull();
  });
});
