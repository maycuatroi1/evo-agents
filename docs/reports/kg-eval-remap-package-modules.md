# KG eval: remap package-module answers

This report records the tune measure of evo-agents' knowledge graph before and after the eval remaps an answer
file that became a package (`kg/serve.py` to `kg/serve/`) to the right module, instead of to a wrong file.

## Before

Measured 2026-12-12 against the deployed hub: evo-agents CLI 0.84.0, newest succeeded build 56904 (2415 runs,
content hash sha256:8c51799c2f0b), eval set `evo-agents` version 3, split tune, method `kg_search`, limit 10,
scope all, backend hub.

Commands (scratch files under `$TMPDIR`):

    evo-agents hub kg eval-set pull --project evo-agents --split tune -o $TMPDIR/tune.jsonl
    evo-agents kg eval --project evo-agents --split tune --method kg_search --json $TMPDIR/tune.jsonl

The stored answers are scored as the set holds them: the CLI run skipped no question.

| Type         | n   | skipped | hit@5  |
|--------------|-----|---------|--------|
| plan-step    | 370 | 0       | 0.2541 |
| transcript   | 71  | 0       | 0.0000 |
| identifier   | 142 | 0       | 0.3944 |
| chat         | 12  | 0       | 0.6667 |
| concept-code | 52  | 0       | 0.4615 |
| all          | 647 | 0       | 0.2813 |

Overall for `all`: recall@1 0.0866, recall@5 0.1890, MRR 0.1713.

Package-module answers: 13 tune questions list `kg/serve.py`, `kg/rank.py`, `hub/blobs.py` or
`worker/credentials.py` among their answers. All four paths are packages in the tree now (`evo_agents/kg/serve/`,
`kg/rank/`, `hub/blobs/`, `worker/credentials/`). 7 of the 13 hit within rank 5 and 6 miss: `agent-hub#6`,
`kg-assertion-layer#3`, `kg-assertion-layer#6`, `transcript-2493036988`, `transcript-8ab4367c42` and
`identifier-evo-agents-HUB_DEGREE`. The CLI output does not say which misses come from a wrong remap of the
answer file, so that split is not visible here.

## After

Measured 2026-12-11 after the remap was merged into main (PR #1025, d388536f6). The hub deploy, workflow run
48838783435, succeeded at 17:45Z. Both measures used evo-agents CLI 0.84.0. The graph was build 56972 (2415 runs,
content hash sha256:286b4e5a09a0). The eval set, split, method and commands were the same as under Before.

| Type         | n   | skipped | hit@5  |
|--------------|-----|---------|--------|
| plan-step    | 370 | 0       | 0.2541 |
| transcript   | 71  | 0       | 0.0000 |
| identifier   | 142 | 0       | 0.3944 |
| chat         | 12  | 0       | 0.6667 |
| concept-code | 52  | 0       | 0.4615 |
| all          | 647 | 0       | 0.2813 |

Overall for `all`: recall@1 0.0866, recall@5 0.1890, MRR 0.1713, the same as Before.

Package-module answers: the same 13 tune questions score the same as before, 7 hits and 6 misses. Each id keeps its
result: `agent-hub#6`, `kg-assertion-layer#3`, `kg-assertion-layer#6`, `transcript-2493036988`,
`transcript-8ab4367c42` and `identifier-evo-agents-HUB_DEGREE` still miss.

Remapped count in this measure: 0. The CLI tune eval (`evo_agents.kg.eval.core`) scores each stored answer path
as written and never calls `GraphCommits.moved`. The remap runs only in the hub's graph health
(`evo_agents/hub/server/kg/service/health.py` and `optimize.py`, through `drop_stale`), where a gone answer is
remapped or set aside as stale. So this measure can show only that the change costs nothing on tune, which a3 asks
for. It cannot show the gain. The gain shows in the retrieval eval of `evo-agents hub kg health` from the first
build measured after the deploy. Build 56904, measured at 17:40Z before the deploy, had 385 questions (85
holdout), 412 steps left out and kg_search hit@5 0.6753.

Verdict: keep. Overall hit@5 did not fall (0.2813 before and after), and no type fell.
