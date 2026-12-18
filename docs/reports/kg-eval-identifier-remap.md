# KG eval: identifier answers follow their live symbol before git renames

This report records the holdout measure of evo-agents' knowledge graph before and after `GraphCommits.moved()`
looks up the one live file that defines an identifier question's symbol before it follows recorded git renames
(PR #1096, 931e2f08d). The change touches what is scored, not ranking: read a difference in hit@5 as eval repair.

## Before

Source: `evo-agents hub kg health --project evo-agents --json`. PR #1060 made `moved()` follow renames first;
from build 60931 to build 61480 the holdout went from 85 to 98 questions and from 0.6824 to 0.6224 hit@5, and
identifier questions went from 24 at 0.9583 to 28 at 0.8571. The last measure before PR #1096, build 62373
(measured 2026-12-18T06:40Z), read the same: holdout hit@5 0.6224, identifier hit@5 0.8571.

## After

Source: `evo-agents hub kg health --project evo-agents --json`, read by the project's Orchestrator (this run had
no hub sign-in) and relayed in decision #3630. Build 62576 read evo-agents main at 931e2f08d, finished
2026-12-18T11:35:30Z and was measured at 2026-12-18T12:41:50Z. Eval set `evo-agents` version 3 (digest
d22ad54f...), 45 answers remapped.

| Measure             | n  | Before (build 61480) | After (build 62576) |
|---------------------|----|----------------------|---------------------|
| holdout hit@5       | 98 | 0.6224               | 0.6327              |
| identifier hit@5    | 28 | 0.8571               | 0.8929              |

Holdout after: MRR 0.3926, recall@5 0.4445. Identifier after: MRR 0.8135, recall@1 0.75.

Both hit@5 figures are at or above the build 61480 baseline, so acceptance a4 holds. Identifier hit@5 rose by one
question of 28, and stays below the 0.9583 of build 60931 on its 24 questions.
