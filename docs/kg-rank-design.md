# kg_search rank design and latency budget

This is the design note of step 1 of the plan kg-hub-serve-latency-2. Its bar is a server-side `kg_search` p95
under 25 ms on the hub. On round 2 of kg-hub-serve-latency (2026-11-30) the hub measured a server-side p95 of
1,061 ms, with the walk's rank phase at 495 ms of it. The note measures the rank of today and three candidates
in process, chooses one, and sets the per-phase p95 budget that steps 2 (rank), 3 (the rest of the search path)
and 4 (the delta load) work to.

In short: the walk stays, computed over numpy arrays instead of Python dicts (the "array walk"). It gives the
same order as `ppr.order` on all 240 questions for both readers measured, and its rank p95 is 8.5 ms in the
search path against 62 ms for the walk of today. The rank budget is 5 ms and the whole call's budget 24.5 ms. Text
retrieval, at 109 ms p95 locally, is now the largest phase, and step 3 has to cut it the most.

## The graph and the method

The hub's build cannot be loaded on this machine. The hub has no route that exports a build, and its builds run
in the hub's builder against Postgres. The measure ran instead on a local build of the evo-agents sources, made
with `evo_agents.kg.bench.rows_file.build` from a harness that holds two sources: the evo-agents repo at
`origin/main` (label public) and the evo-agents harness, with its history (label internal). The graph has
83,860 nodes and 307,426 edges (49,912 units):

| Kind | Nodes |
| --- | --- |
| Symbol | 63,698 |
| Commit | 7,438 |
| File | 6,165 |
| Section | 4,076 |
| PlanStep | 1,299 |
| Directory | 680 |
| Document | 312 |
| Plan | 159 |
| Repo, Seam, Source | 33 |

The hub's build 44940 has 131,865 nodes and 541,216 edges: 1.6 times the local graph in nodes and 1.8 times in
edges. It also holds what the local build lacks: entity nodes (the hub's strategy is `entity-graph-all`), chats,
pull requests and the super-board source. A walk on the hub can therefore start from entity seeds, which the
local graph never does. The per-question cost of the walk scales with the subgraph it reads, which `max_nodes`
caps at 3,000, so it should carry to the hub. The per-snapshot costs scale with the edges, so the hub figure is
about 1.8 times the local one.

How the numbers were taken:

- Questions: the 240 remapped tune questions
  (`research_notes/omnigraph-benchmark/tune-v2-remapped-2026-11-29.jsonl` in the harness).
- Settings: the walk settings of the hub's evo-agents project (`hops` 2, `fanout` 60, `widen` 80, `max_nodes`
  3000, `seeds` 40, `steps` 30, `damping` 0.5, `keep` 60, `top_matches` 3, `passage_seed` 0.05, `conf_floor`
  0.5).
- Call: `evaluate.run_kg(session, "kg_search", question, 10, 3000)` on a `RowsSession` over the snapshot, inside
  `call_timing.timing()`. The phases are the ones the hub reports in `Server-Timing`. Each candidate replaced
  `ppr.order`, the one call `KgSearch._ranked` makes under `phase("rank")`, so the rest of the path is unchanged.
- Warm-up: 15 questions first, as a served snapshot is warm after its first calls. The cold run below clears the
  walk's link cache before each question instead.
- Readers: the sink `claude-code@anthropic` (internal clearance, reads both sources) for every candidate. The walk
  of today and the array walk were also run for a sink that reads only public rows, to check that the array walk
  hides what the walk hides.
- Machine: 4 cores, shared with other jobs. A p95 moves by up to 30 % between runs here, so compare the designs
  by their ratios.

## Where the time goes today

In process, warm, the walk of today (`ppr.order`):

| Phase | p50 ms | p95 ms |
| --- | --- | --- |
| rank (`ppr.order`) | 45.1 | 61.8 |
| text retrieval (`search_scored`) | 36.4 | 109.0 |
| terms (52 of 240 calls) | 13.8 | 20.1 |
| search, all of the above and entities, mentions | 84.2 | 172.6 |
| pack | 9.4 | 37.8 |
| of it, snippets (`matched`) | 6.8 | 30.3 |
| of it, code lines (`_with_code`) | 0.1 | 12.6 |
| total | 93.8 | 202.5 |

hit@5 0.7917, tokens_per_file 346.4.

Cold, with the walk's link cache (`SnapshotView.walk_links`) cleared before each of 80 questions: rank p50 96 ms,
p95 135 ms. That cache is built per node in Python the first time the walk reads it, and a new snapshot starts
without it. The hub serves a new build about every 5 minutes, so its walk runs cold often. Add 1.8 times the
edges, entity seeds and a CPU shared with the rest of the api, and this part of the code most likely accounts for
the hub's 495 ms rank p95.

## Candidates

Each candidate's arrays are built once per snapshot and reused by every call. "Prep" is that one-time cost on
the local graph. The rank p95 is the rank phase inside the search path. Search and total include the text
retrieval, whose p95 ranged from 109 to 118 ms over these runs, so the rank difference shows best in the rank
column.

| Design | rank p50 / p95 ms | search p95 ms | total p95 ms | hit@5 | tokens_per_file | same top 5 as today | memory per snapshot | prep |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A. walk of today (`ppr.order`) | 45.1 / 61.8 | 172.6 | 202.5 | 0.7917 | 346.4 | 240 / 240 | link cache, grows per node read | none (paid in calls) |
| B. array walk | 7.1 / 8.5 | 131.2 | 158.7 | 0.7917 | 346.4 | 240 / 240 (every list the same) | 10.1 MB walk CSR, 0.4 MB masks per reader | 0.22 s CSR, 0.27 s deprecated bits |
| C. one-hop rank with a precomputed prior | 1.8 / 1.9 | 125.6 | 154.6 | 0.7833 | 344.4 | 192 / 240 | B's CSR and 0.7 MB prior | B's and 0.16 s PageRank |
| D. vector rank (fused with the text order) | 1.3 / 2.8 | 135.1 | 165.6 | 0.7875 | 347.7 | 201 / 240 | 19.5 MB local subset; 540 MB at hub size | embeddings at build: 8.5 min for 12,724 rows |

How each works and keeps read labels:

- **A** grows a subgraph from the seeds with `ppr.Reader`. Each node and edge it reaches passes
  `Visibility.seen` before it joins, and the PageRank runs only over that subgraph. The cost is Python per edge
  read: up to `widen` 80 frontier nodes times `fanout` 60 links on each of 2 hops.
- **B** computes the same walk over arrays. The details are under "The choice" below.
- **C** computes a PageRank of the whole walk graph once per snapshot, over only the nodes and edges every reader
  reads (lowest clearance, no audience), so no score passes through anything hidden. A call then ranks the
  seeds' visible one-hop neighbours by the text score of the seeds that reach them, the edge weight and the
  prior, all vectorised. Its quality comes from the one-hop expansion and not from the prior: with the prior's
  weight at 0, 0.5 and 2, hit@5 was 0.7833, 0.7833 and 0.7875.
- **D** embedded the 12,724 file-level nodes (File, Document, Section, Plan, PlanStep, Directory, Repo, Seam,
  Source) and the questions with `paraphrase-multilingual-MiniLM-L12-v2` (384 dimensions). A call takes the 40
  visible nodes nearest the question by cosine, with hidden nodes set to minus infinity before the top-k, and
  fuses them with the text order by reciprocal rank (`semantic.fuse`, weight 0.5). The rank column leaves out the
  query's embedding, which took 8.0 ms p50 and 13.0 ms p95 with this small model on 3 threads.

## The choice: the array walk

The array walk (B) keeps the walk and its results and removes the Python loop per candidate. In the full search
path it returned the same result list as `ppr.order` on 240 of 240 questions, for the internal reader and for the
public-only reader (hit@5 0.5458 and tokens_per_file 472.6 for both). hit@5 and tokens_per_file are therefore
exactly those of today. `tests/kg/test_walk.py` keeps its meaning, and step 5 tunes the same rank it measures.
The prototype is `scripts/kg_rank_spike.py`.

### Data layout

Per snapshot, the walk CSR (for one `(conf_floor, entity_code)` pair):

| Array | Type | Length | Holds |
| --- | --- | --- | --- |
| `start` | int64 | nodes + 1 | where each node's entries begin |
| `other` | int32 | 2 x walked edges | the node at the other end |
| `edge` | int32 | 2 x walked edges | the edge's number, to read its mask |
| `w` | float64 (float32 is enough) | 2 x walked edges | `ppr.weight`: relation weight x status weight x confidence |

Each edge the walk follows (weight above 0, not a loop) appears twice, once under each end, since the walk reads
edges either way. A node's entries are sorted heaviest first, then by the other end's number, then by edge number.
Node numbers follow id order (`Snapshot.ids` is sorted), so this is the order `walk_links` keeps today, and
"first visible entry per other end, at most `fanout` of them" equals `Reader.links`. Locally there are 588,704
entries in 10.1 MB. At hub size that is about 1.08 million entries in about 19 MB, or 15 MB with float32 weights.

Per reader, cached on its `Sight` beside `within` and keyed by clearance and the deprecated flag: `node_ok` and
`edge_ok`, a bool per node and per edge (0.4 MB locally, 0.7 MB at hub size). `snapshot_masks` holds at most 64
sights, which at hub size is 43 MB of masks at most. Bit-packing them or holding fewer is a choice step 2 may
make.

Per snapshot, two bool arrays mark the deprecated nodes and edges. Today they are read from each row's props, a
0.27 s Python scan. They belong in the snapshot, made where the rows are read.

### A call

1. Seeds: `ppr.seed`'s rule over node numbers. The matches are kept by `node_ok`. Entity seeds count their
   visible documents from the `mentions` partition's in-edges, masked by `edge_ok` and `node_ok` of the source.
   Fallback seeds need the hop-1 subgraph, which is the same set of nodes and edges as the first hop of the main
   subgraph, so step 2 can compute it once and reuse it.
2. Subgraph, per hop: the frontier's entries are gathered in one vectorised slice of the CSR (a repeat and
   arange over `start`), then masked by `node_ok[other] & edge_ok[edge]`. Duplicate other ends are dropped
   keeping the first entry, each owner keeps its first `fanout`, new nodes are admitted in the order first met up
   to `max_nodes`, and the mass passed on is summed with `bincount`. The next frontier is the `widen` best by
   mass, ties by number.
3. Walk: the subgraph's edges become a sparse matrix (`scipy.sparse`, already a dependency of the hub image), and
   the `steps` iterations are a matrix-vector product each, with the same restart and the same handling of nodes
   without out-edges.
4. Order: the hop-1 degree penalty, `keep` and the order of `ppr.order` are applied with `lexsort` and `isin`.

Most of the prototype's time is in the subgraph and the walk, in about equal parts. Step 2 can reach the 5 ms budget by
reusing the hop-1 gather (step 1 above), replacing the hashing `np.unique` calls with sorted runs, keeping the
arrays int32 and float32, and dropping `steps` when the walk has settled (`ppr.TOL`). If the hub's entity seeds
make the walk too slow, step 2 should measure there first: entity seeds change the seed count, not the subgraph cap.

### Where it is computed

- **Full load** (`Snapshot.made`): build the walk CSR with one `lexsort` (0.22 s locally including the weights,
  0.16 s of it the sort; about 0.4 s at hub size) and the deprecated bits from the rows as they are read. The
  stated edges' confidence should come from a float array the rows fill, not from a Python loop over the stated edges
  (up to 117,570 here) as in the prototype.
- **Delta** (`Snapshot.apply_changes`, through `snapshot_carry.made`): rebuilding the CSR would cost 0.4 s of
  step 4's 0.5 s, so carry it. Map the kept entries' numbers through `Carry` (`node_old`, `edge_old`), drop the
  entries of edges the delta removed, and re-sort only the rows of the nodes whose edges changed, as an overlay
  that a full load folds back in. The gather in a call reads an overlay row in place of the base row when there
  is one. The cost is then in proportion to the edges the delta wrote. The deprecated bits are carried the same
  way.
- **First call of a reader on a snapshot**: the masks, a numpy gather of `Sight.within` by policy number (1.2 ms
  locally). A delta that adds policies makes the masks again on the first call, which stays inside one call's
  budget only if the gather is the whole cost. A full rebuild of `Sight.within` over many policies is not.

The walk of today builds `walk_links` lazily during calls, which is where the cold p95 of 135 ms comes from. The
array walk moves that cost to the load and keeps it out of every call.

### Read labels

The masks are the walk's only test of visibility, applied where `ppr.Reader` applies `shows` and `seen`: to
every seed, to every entry before its other end can join the subgraph, and to every edge before it carries
mass. A node or edge outside `node_ok` or `edge_ok` never enters the arrays the walk reads, so its score, its
degree and its mass stay out, as today. `node_ok` is `Sight.within(clearance)[policy of the node]`: the
reader's audience and clearance, which is `Visibility.label`, and `not deprecated` unless the call asks for
deprecated nodes. `sees_all` gives all-true masks. A named graph (`scope`) is a membership mask of the same
kind: a node is in it when `GraphScope.holds_node` says so, an edge when `GraphScope.holds_id` holds both of its
ends, and the masks are made once per build, reader and scope and kept (`snapshot.walk.scope_arrays`). A build file
whose provenance is not memory-only (`Asking`, `StoredProvenance`) walks a scoped reader with the loop: the masks ask
provenance of every node of the build, not only of the walked ones. The read-label algebra and its proofs do not change
(a non-goal of the plan). The public-only reader's identical results are the check, and step 2 adds it to
`tests/kg/test_walk.py`: hidden nodes and edges in the graph, and the order of `ppr.order` from the array walk.

One caution for step 2's tests: the stand-alone prototype matched `ppr.order` on 240 of 240 orders for the
internal reader and 239 of 240 for the public-only one. The one miss is a near-tie that scipy's summation order
settles the other way from the dict loop's. Compare orders with ties within `ppr.TOL` allowed, or keep one
summation order in both.

## Rejected designs

- **C, one-hop rank with a prior.** Fastest at 1.9 ms p95, and hit@5 0.7833 stays above the 0.77 floor, but
  it changes the top 5 of 48 questions and drops 2 hits. The prior adds nothing measurable, so it reduces to a
  one-hop expansion. A prior computed for the lowest reader also ranks every internal node at 0, which biases
  against the rows an internal reader most needs. A prior per reader class would fix that, at the price of one
  PageRank per class per snapshot. It also replaces the walk that `test_walk.py` and step 5 rest on. It stays the
  fallback if the array walk cannot reach 5 ms on the hub.
- **D, vector rank.** The local quality is close (hit@5 0.7875), but at hub size it does not fit:
  - Memory: bge-m3 vectors of 1,024 dimensions for 131,865 rows are 540 MB per snapshot in float32. The api was
    OOM-killed holding two whole snapshots.
  - Time: a brute-force product at that size took 45 ms p50 and 64 ms p95 here, and float16 in numpy took 2 s
    (no BLAS path). An ANN index (no HNSW library is installed) would answer in about 1 ms, but building it is
    minutes and its deletions only mark rows, which does not fit a 1 s delta.
  - Query: embedding the query alone took 8 ms p50 and 13 ms p95 with a model a fifth the size of bge-m3, so
    bge-m3 on the api's CPU would spend the whole 25 ms by itself.
  - Data: the hub's current build holds no vectors ("0 of 0 rows hold a vector"), and docs/kg-semantic.md shows
    fusion gave no hit@5 on the evo-agents questions.
- **A truncated PPR per node, stored at build.** Not prototyped. It needs one PPR per node, or the fill-in of
  powers of the adjacency matrix, truncated to a top-k per node. That is minutes per build and tens of MB. It
  leaks across labels unless computed per reader class, since a score precomputed over all edges carries mass
  through hidden ones. A delta changes the rows of every node within two hops of a changed edge, which can be
  most of the graph through a hub node.
- **Keeping `ppr.order` with a warmed link cache.** Warming `walk_links` for every node at load is a Python loop
  over every edge per snapshot (not measured; the cold run suggests seconds), and the warm walk is still 62 ms p95.

## Per-phase p95 budget

The budget of the server-side `kg_search` at p95 on the hub, in the phases of `Server-Timing`. "search" is the
search phase without rank and terms, which nest inside it and have budgets of their own. The sum of p95s is at
least the p95 of the sum, so meeting each line meets the bar. Hub figures are round 2 of kg-hub-serve-latency
(pre and terms as the plan quotes them). Local figures are in process with the array walk.

| Phase | Hub p95 ms today | Local p95 ms | Budget p95 ms | Owner |
| --- | --- | --- | --- | --- |
| pre (middleware before the tool) | 62 | n/a | 1.0 | step 3 |
| db (access, graphs, audience, settings, rankers) | 95.2 | n/a | 2.0 | step 3 |
| search, without rank and terms | about 350 (842.7 minus rank and terms) | 109.0 for text retrieval | 7.0 | step 3 |
| rank | 494.8 | 8.5 | 5.0 | step 2 |
| terms | 168 | 21.0 | 2.0 | step 3 |
| pack (snippets, code lines, text) | 89.2 | 37.0 | 4.0 | step 3 |
| rerank (plugin rankers) | 84.3 | n/a | 2.0 | step 3 |
| serialise | 1.1 | n/a | 0.5 | step 3 |
| the rest: branch, policy, snapshot, queue, thread, envelope, note | about 3 (queue 2.4) | 0.1 | 1.0 | step 3 |
| **total** | 1,061.0 | 158.7 | **24.5** | |

The array walk meets rank's budget once step 2 finds a factor of 1.7. The rest of the path is far over. In process,
text retrieval (`search_scored`: WAND top-k, phrase and substring checks, the trigram lane) has a p50 of 36 ms and
a p95 of 109 ms, and it must fall to 7 ms. In pack, the snippets of `matched` (30 ms p95) and the code lines (13
ms) must fall to 4 ms together. Neither depends on the rank design. The db and pre lines are the hub's reads and
middleware, which the local measure does not run. Step 3's text names their causes.

## Reproducing

The build, the settings and the measure scripts lived in a scratch directory; only the array walk's prototype
is kept in the repo. To compare it with `ppr.order` on a rows build:

```
EVO_KG_HOME=<home with <project>/settings.json holding the walk settings above> \
  .venv/bin/python scripts/kg_rank_spike.py <rows dir> <harness dir> <sink> <questions.jsonl>
```

It captures the `(store, scored, walk, visibility)` that `KgSearch._ranked` hands `ppr.order` on each question,
then times both and counts the orders that match. On the local graph it printed:

```
per snapshot and reader: 0.514 s (walk CSR, deprecated bits, masks)
ppr.order: p50 36.90 ms, p95 69.37 ms, same order as ppr.order 240/240
array walk: p50 7.24 ms, p95 23.64 ms, same order as ppr.order 240/240
```

for the internal reader, and for the public-only reader:

```
per snapshot and reader: 0.513 s (walk CSR, deprecated bits, masks)
ppr.order: p50 28.85 ms, p95 43.72 ms, same order as ppr.order 240/240
array walk: p50 6.06 ms, p95 7.49 ms, same order as ppr.order 239/240
```

The stand-alone p95 of the internal run (23.6 ms) was taken back to back with `ppr.order` on a shared machine.
In the search path the same code gave 8.5 ms, which is the figure the budget uses.

## The rank modules

### The walk

`evo_agents/kg/rank/ppr.py` follows HippoRAG 2 (Gutiérrez et al., arXiv 2502.14802): a random walk with restart seeded
at the entities and passages a query matches, so a passage that many matching entities reach over a few hops rises
even when its own words miss the query. It runs only when the project's KG settings have a `walk` key.

- Seeds. An entity node (`entity:<kind>:<name>`) among the text matches restarts the walk by its text match divided by
  the number of documents that mention it; any other match by `passage_seed` (0.05, HippoRAG 2's
  `passage_node_weight`) times its text match. A graph with no entity among its matches seeds at the text matches
  alone, the best weighed most and a node of many edges less (`fallback_seeds`).
- Subgraph. Edges are read up to `hops` from the seeds, both ways, at most `fanout` per node and `max_nodes` in all. An
  edge weighs its relation (`REL_WEIGHTS`) times its status (`STATUS_WEIGHTS`) times its confidence when it was not
  read from a source; one under `conf_floor` carries nothing.
- Visibility. The walk never enters a node or an edge its reader does not see: `Visibility.seen` is asked of every
  seed, edge and node before it joins the subgraph, so no score flows through a hidden element.
- Order. `damping` (0.5) is the share of the mass that follows an edge at each step, for `steps` iterations. kg_search
  lists the best `top_matches` (3) text matches first, then what the walk reached, each by its score divided by
  log2(2 + its edges in the subgraph), so a hub that touches every seed cannot outrank the best matches.

### Locating code

`evo_agents/kg/rank/locate.py` reads the text matches of a code question again, as a developer reads a bug report,
in four steps that train nothing:

1. Anchors: what the text names exactly (a path, a traceback line and the symbol holding it, a dotted, camelCase or
   snake_case name, a backticked word), looked up by exact name; a name many nodes carry anchors each less.
2. Neighbours: the best nodes lend part of their score along calls, inheritance, overrides and imports, and the
   commits that match the query lend to what they changed or mention. Only parsed edges, or resolved ones of
   `CONF_FLOOR` or more, carry anything.
3. Files: a file scores its best node plus a little of the next ones.
4. Regions: the best symbol of each file in the order of the files, then the next ones, so five results are five
   places.

A graph that is not code is left in the text order: `arrange` returns None unless most of the best matches are code.
The numbers of `Params` are tuned from outside the module on the tune part of `kg bench` (docs/kg-bench.md).

### Exploration

`evo_agents/kg/rank/explore.py`: on a share `RATE` (5%) of the searches agents make on the hub, a candidate no agent
read yet (no `node_asked` row), drawn from the next `POOL` past the results, goes to rank 4 or 5 (only a rank within the caller's limit, so a limit of 3 never
explores and a limit of 4 explores rank 4 only), and the result's last
line names it with its chance (`MARK`). The session facet keeps that chance with the search's label, so clicks on such
candidates measure how far down agents look (`evo_agents.kg.asked.propensities`) and an unread node gets a chance to
be learned. Only the hub's agent sessions explore; local sessions, the eval and the tests do not.
