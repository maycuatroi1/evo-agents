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
deprecated nodes. `sees_all` gives all-true masks. kg_search's visibility carries no named graph (`scope`); a
caller that adds one adds a membership mask the same way. The read-label algebra and its proofs do not change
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

## Serving under load

Step 1 of the plan kg-search-fast-under-load: the baseline of the production hub with the code of today, measured on
2026-12-03 before any change of the plan; where the time goes while the hub loads a graph; what the Jev rerank gives;
and the serving design steps 2 and 3 build. The hub ran release 0.78.3 (`GET /v1/health`), main at 4b52421. Every
figure below was measured from outside the hub, through its REST API; what could not be measured that way is listed
at the end of the section.

In short: the hub's `kg_search` p95 is 606 to 640 ms when no graph loads and 1,033 ms around a delta, six times the
100 ms bar. The graph is unavailable for 17 minutes after each deploy (a whole read of 997 s) and for 11 more when
the api drops it for memory. A delta apply stalls the api's event loop: `/v1/health/live` p95 goes from 75 ms to
429 ms. The Jev rerank is off in the project, yet its gate costs 36 to 42 ms p50 on every call; turned on, it lowers
hit@5 from 0.733 to 0.654. The chosen design moves the graph out of the api into one `kg-serve` service that keeps a
snapshot on a volume, answers from the build it holds while it applies the next, and drops the rerank from the
synchronous path.

### Baseline

Per-phase p50/p95 in ms, from `structuredContent.timing_ms` of 240 `kg_search` calls (the questions of
`tune-v2-remapped-2026-11-29.jsonl`, limit 10, one at a time), with the harness's phase script:

```
EVO_HUB_URL=<hub> EVO_HUB_TOKEN=<token> python3 research_notes/omnigraph-benchmark/hub_kg_search_phases.py \
  research_notes/omnigraph-benchmark/tune-v2-remapped-2026-11-29.jsonl kg_search
```

| Phase | Idle 1 (20:19 UTC) | Idle 2 (20:32 UTC) | Around a delta (20:29 UTC) |
| --- | --- | --- | --- |
| total (Server-Timing) | 176.3 / 606.5 | 223.8 / 640.8 | 273.1 / 1,033.6 |
| HTTP, client side | 227.3 / 666.5 | 282.9 / 736.3 | 337.6 / 1,131.9 |
| pre (middleware) | 4.5 / 25.2 | 6.7 / 24.4 | 8.7 / 40.3 |
| db (access, graphs, audience, settings, rankers) | 0.4 / 13.9 | 0.4 / 1.1 | 0.4 / 99.7 |
| queue (wait for a thread of the kg pool) | 0.2 / 2.4 | 0.3 / 1.8 | 0.3 / 2.9 |
| thread (the tool in the pool) | 127.6 / 526.8 | 181.3 / 542.0 | 212.9 / 738.5 |
| of it, search | 121.7 / 514.5 | 171.3 / 527.8 | 205.5 / 674.1 |
| of search, rank | 34.6 / 170.5 | 77.7 / 168.7 | 97.2 / 224.9 |
| of search, terms (65 calls) | 16.2 / 140.3 | 44.6 / 149.3 | 42.3 / 163.2 |
| of search, mentions | 1.5 / 7.6 | 1.7 / 10.0 | 1.6 / 9.9 |
| pack | 3.4 / 14.0 | 4.7 / 15.5 | 5.3 / 21.4 |
| resume (thread done to loop running again) | 0.5 / 10.2 | 2.5 / 12.4 | 3.2 / 17.4 |
| rerank (plugin rankers; Jev's rerank is off) | 35.9 / 90.5 | 41.9 / 111.8 | 38.4 / 178.5 |
| snapshot (wait for a newer build) | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.1 |

`kg_status` before and after each idle run named the same held build (49961, then 50079), `loading_s` null and no
new entry in `snapshot.loads`. The delta run began 2 s after build 50079 finished: `snapshot.loads` shows it applied
by delta (`read_s` 1.96, `apply_s` 8.80, held 10.8 s and first served 11.7 s after the build finished, change note of
6 parts, 40 KB). The idle runs did overlap a build running on `worker-kg`, as every run that day
did: the project builds back to back, about every 16 minutes.

Quality on the same 240 questions and on the holdout split, both on build 50079 with the rerank off as the project
has it:

```
evo-agents kg eval --project evo-agents --method kg_search --backend hub \
  research_notes/omnigraph-benchmark/tune-v2-remapped-2026-11-29.jsonl
# all  kg_search  240  R@1 0.229  R@5 0.493  HIT@5 0.733  MRR 0.467  TOK/FILE 404  P95 MS 784
evo-agents hub kg measure --project evo-agents --split holdout --json
# build 50079, 99 questions: hit@5 51.52, tokens_per_hit 385.6, tokens_per_file 596.2
```

`kg eval` signs in as the run's agent when `EVO_RUN_ID` is set, and that reader does not see the chat messages the
chat questions point to: run inside a worker's run it gave hit@5 0.708 (chat 0.000 against 0.667). The figures above
ran with `EVO_RUN_ID` unset, as a member, which is how round 3 of kg-hub-serve-latency-2 measured 0.804. The baseline
is below that round on all three bars of a6 (0.733 against 0.77, 404 against 350 tokens per file, 51.52 against
60.61 on holdout). The serving changes of this plan do not change ranking; the drop since 2026-11-30 is a separate
regression.

Loads and memory, from `structuredContent.snapshot` of `kg_status` (the list keeps the last six loads):

| Build | Path | Reason | Began (UTC) | Seconds | Served after the build finished |
| --- | --- | --- | --- | --- | --- |
| 49827 | whole | first read (api start) | 18:55:40 | 997.5 | 1,173.0 s |
| 49827 | whole | dropped for memory | 19:21:13 | 667.2 | never (49848 replaced it first) |
| 49848 | whole | newer build, no notice | 19:32:21 | 581.9 | 1,183.3 s |
| 49849 | whole | newer build, no notice | 19:42:04 | 708.4 | 946.6 s |
| 49916 | whole | newer build, no notice | 19:53:53 | 650.0 | 678.9 s |
| 49961 | delta | | 20:13:38 | 15.2 | 16.9 s |
| 50079 | delta | | 20:29:20 | 10.8 | 11.7 s |

The api's RSS at rest was 5,525 to 5,563 MB, above its `pressure_mb` of 5,376 (75 % of `mem_limit` 7 GiB), and
6,098 to 6,297 MB at the end of a whole read.

### Where the time goes

Measured, from the runs above and two probes: the same `kg_search` query 60 times in a row (a fixed workload, so its
spread is the host's, not the questions'), and `GET /v1/health/live` every 0.5 s beside the phase runs.

- The api's event loop stalls while a delta applies. `/v1/health/live`, an endpoint that does no work, had a p95 of
  75.6 and 74.3 ms in the idle runs (max 170 and 326 ms) and 429.4 ms in the delta run, with 1,212 ms and 1,657 ms
  answers inside the apply window. `Snapshot` apply runs in `asyncio.to_thread(kg_graph_delta.applied, ...)` under
  `uncollected()` and, unlike a whole read (`_made`), outside `pacing()`: the thread keeps the GIL until the
  interpreter takes it away. The three `kg_search` calls inside the window took 1,462 ms at the median (the same
  questions took 482 ms in idle run 2) and up to 3,625 ms, nearly all of it in the pool thread (rank alone 2,041 ms
  on one), while `queue` stayed under 3 ms. The calls were slowed, not queued.
- The first minute after the swap is slow too. Paired question by question with idle run 2, calls in the 30 s after
  the new snapshot was held had a median total of 469 ms against 227 ms, and 620 against 383 ms in the next 30 s;
  past 60 s the two runs matched (183 against 196 ms). terms (97 against 26 ms) and rank (159 against 73 ms) carry
  most of it. By the code, the per-reader masks and walk caches of a new snapshot are made on first use, in the calls,
  and the old snapshot is freed meanwhile; that cause was read from the code, not measured in the process.
- A call waits in `SnapshotCoordinator.current` when it reads the new head before the snapshot holds it. The phase
  runs never did (`snapshot` 0.0 ms p95, the delta run included). A second delta probe (build 50097, one fixed
  question back to back and `/v1/health/live` every 0.25 s, 836 calls from 20:42:30 to 20:47:30) caught one: a call
  sent 23 ms after the build finished waited 4,985 ms in `snapshot`, the whole FRESH_WAIT, and was then answered from
  the old build (6,442 ms over HTTP). The apply took 13.7 s (read 4.5 s, apply 9.1 s); the five calls inside it had a
  median total of 1,153 ms (p95 3,503) against 216 ms (p95 406) before, health p95 was 1,192 ms (max 1,436) against
  75 ms, and the totals came back to 463, 416 and 213 ms at the median in the 0 to 30 s, 30 to 60 s and later windows
  after the swap. Calls that do not read the new head never wait, so the wait is rare but costs the full 5 s.
- After the api starts the graph is not served for the length of a whole read from Postgres: 997.5 s on 2026-12-03
  (an api start at 18:55; the REST API does not say why, and the last merge into main was at 16:18), 636.4 s after
  the deploy of 2026-11-30. The api then sat above its memory pressure line and dropped the graph it had just read (19:21),
  which cost another 667 s with nothing served. Each notice that arrives while a whole read runs is answered "not
  held: the next read loads it", so the next build reads every row again: three whole reads of 582 to 708 s followed
  before a delta could apply. From that start to the first delta at 20:13, the project was served
  nothing for 28 minutes and an old build for the rest.
- When no graph loads, the time is in the pool thread and is spread by the host. The same query 60 times gave rank
  p50 81.1 and p95 128.0 ms and a total p95 of 493.3 ms; in process on a quiet machine the array walk's rank p95 was
  8.5 ms and text retrieval's 109 ms (sections above). The pool is not the bottleneck (`queue` p95 under 2.5 ms).
- The rerank phase costs time with the rerank off. Jev's `rerank` is `off` in the project's config (since
  2026-10-28), so the ranker answers no order; it still opens a transaction to read the plugin's project row, config
  and sink (`automatic.setup`) on every call, which is the 35.9 to 41.9 ms p50 and 90.5 to 111.8 ms p95 of `rerank`
  above (84.5 ms p50 for the fixed query).

### The Jev rerank, on and off

Same 240 questions, build 50079, `EVO_RUN_ID` unset, the only change the project's Jev config
(`evo-agents hub plugin config jev --project evo-agents --set rerank=on`, set back to `off` 3 minutes later; the run
cost 0.0073 USD of Jev):

| Rerank | hit@5 | R@5 | MRR | tokens_per_file | rerank phase p50 / p95 ms |
| --- | --- | --- | --- | --- | --- |
| off (as configured) | 0.733 | 0.493 | 0.467 | 404 | 41.9 / 111.8 |
| on | 0.654 | 0.441 | 0.464 | 451 | 532.2 / 694.1 (40 calls) |

The rerank lowers hit@5 by 0.079: it lifts concept-code questions (0.392 to 0.431) and costs plan-step (0.840 to
0.670) and chat questions (0.667 to 0.417). It also costs half a second per call. It is not worth keeping on the
synchronous path.

### The chosen design

- **One `kg-serve` service holds the graph (a3, a5).** A new service of `deploy/hub/docker-compose.yml`, the same
  image with its own command, holds the snapshots that the api holds today (`SnapshotCoordinator`, the kg pool, the
  listener on `kg_graph`). It makes and applies them in its own process, so a load takes no GIL and no event loop
  turn from the api; the a5 runs above put that cost at a 5.7 times higher health p95 today. The api keeps every
  route, and answers the kg tools by asking `kg-serve` on the compose network. The graph lives in `kg-serve` alone,
  one replica: two api containers during a later rollout (plan hub-image-locked-and-patched) share it instead of
  holding a copy each.
- **The snapshot is kept on a volume (a3).** After each load, `kg-serve` writes the snapshot it holds to a volume
  (`kg-snapshots`), keyed by build id and a format version. At start it reads the newest file it finds and applies the
  deltas of the builds after it, instead of reading every row. A file of another format version, of a build Postgres
  no longer has, or that fails to read is dropped, and the load reads Postgres as today, with the reason in
  `snapshot.loads`. The volume is a cache: deleting it costs one whole read. The 60 s bar of a3 holds whenever a file
  is there, and the whole read remains the fallback.
- **A load never takes the build held away (a4).** `kg-serve` answers every call from the build it holds while it
  reads or applies the next (no FRESH_WAIT on its read path), paces the apply as it paces a whole read, makes the new
  snapshot's masks and walk caches for the readers of the last minutes before the swap, and queues the notices that
  come during a whole read and applies them after it, instead of reading every row again.
- **The rerank leaves the synchronous path (a4, a6).** It lowers hit@5, so `kg_search` stops awaiting plugin rankers.
  The extension point `rankers` version 1 stays, and `history_search` keeps it. The gate that costs 36 to 42 ms is not
  read on the kg path at all. The handler side in core plugins is left as it is (tech debt of the plan, not a third
  repo).
- **Permissions stay in the api.** The api still resolves the caller, the project grant (`member`), the audience,
  the sink and the label ceiling (`ProjectRules.ceiling`), the named graph and the run's default graph, from Postgres
  as today, and sends them with the call. `kg-serve` reads the snapshot only through the same `SnapshotView` and
  `Visibility` with that reader and ceiling, as `ReadScope` does in the api now; it has no route of its own outside
  the compose network, and refuses a call without the api's shared secret. The file on the volume holds what the
  snapshot in memory holds, and nothing reads it but `kg-serve`.
- **The REST route and kg-protocol-v1 do not change.** `POST /v1/kg/{project}/tools/{tool}`, the shape of
  `ToolResult`, `Server-Timing` and `timing_ms` stay; the hop to `kg-serve` is one more phase (`serve`).

### Budgets

Per-phase p95 of the server-side `kg_search` on the hub, idle, in the phases of `Server-Timing`; "search, rest" is
search without rank, terms and mentions. The sum of p95s is at least the p95 of the sum, so meeting each line keeps
the total under 100 ms. Around a delta the bar is 150 ms: the same lines with half again as much.

| Phase | Hub p95 ms today (idle run 2) | In-process p95 ms after step 3 | Budget p95 ms |
| --- | --- | --- | --- |
| pre | 24.4 | n/a | 4 |
| db | 1.1 | n/a | 2 |
| serve (api to `kg-serve` and back, new) | n/a | n/a | 4 |
| search, rest (text retrieval, entities, resume) | about 200 | about 6 | 30 |
| rank | 168.7 | 2.0 | 25 |
| terms | 149.3 | 2.3 | 15 |
| mentions | 10.0 | 0.2 | 3 |
| pack | 15.5 | 1.3 | 10 |
| rerank | 111.8 | 0 (gone) | 0 |
| serialise, queue, snapshot, branch, policy, envelope | about 4 | 0.0 (envelope) | 4 |
| **total** | 640.8 | **8.5** | **97** |

Step 3 took the rerank off the call: the hub's `kg_search` asks no ranker of a plugin, so the `db_rankers` read and
the `rerank` phase are gone (`history_search` still calls the rankers, v1 unchanged). `db` reads the grant, the
builds and a named graph's sources through `held_reads`, kept 10 s and dropped on a write to their tables. A named
graph walks the snapshot's arrays (`walk.scope_masks`) instead of the ppr loop.

The in-process column is `kg_search` called in one process on a local snapshot, warm, 240 questions of
`tune-v2-remapped-2026-11-29.jsonl`, sink `claude-code@anthropic`, the hub's walk settings: 72,006 nodes and 261,667
edges (55% of the nodes and 48% of the edges of the hub's build, without `web/` and `bench/`), 1.05 GB RSS. It has
no `pre`, `db` or `serve`: those are the hub's. The gap between it and the hub's figures is not the graph's size
alone; what the rest is (load on the api, the event loop) is for the hub's measure after deploy.

Memory. The default `mem_limit`s of the hub compose sum to 29 GiB today (api 7, worker 4, worker-kg 2 x 6, plugins 2,
gateway 1.5, rabbitmq 1, redis 0.5, deliver 1; web has none). `kg-serve` gets `mem_limit` 6 GiB
(`EVO_HUB_KG_SERVE_MEMORY`) and the api goes from 7 to 3 GiB, so the sum rises by 2 GiB, to 31 GiB. The api's
5.5 to 6.3 GB of RSS is mostly the graph's by the code (not measured, see below) and moves with it; whether the api without it fits 3 GiB is step 2's to measure before it lowers the
limit (see below). `kg-serve` keeps the pressure line and the HELD_PROJECTS bound of the api, so a second graph made
beside the first is still dropped for memory rather than killed.

Grace. `kg-serve` has `stop_grace_period: 15s`: a load in flight is abandoned on stop, since the file on the volume
and the deltas after it make the next start cheap. It has a liveness healthcheck like the api's, and the api starts
once it is started, not healthy, so that a slow first read never holds a deploy.

### Not measured

- A whole read after a deploy, with the probes running: no deploy happened during the run, and this step merges
  nothing. Its length and the gap it leaves come from `snapshot.loads` (997.5 s); the a5 figure while a whole read runs
  is step 5's.
- The time in the event loop and the stalls per load phase that the api logs (`kg snapshot load timed`, `stall_s`):
  this measure had no access to the hub machine's logs, only to its REST API.
- The api's RSS without the graph, and the RSS of a snapshot alone: `kg_status` gives the process's RSS only. Step 2
  measures both locally before lowering the api's `mem_limit`.
- How often a call waits in `SnapshotCoordinator.current` under real traffic: the probes saw one wait (4,985 ms) in
  1,076 calls around two deltas; the rate depends on how many calls arrive between a build's end and its hold.
