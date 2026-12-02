# KG eval: stale answer files

This report records the retrieval measure of evo-agents' knowledge graph before and after the eval repair
for stale answers. A question whose answer files are gone from the repo is not a ranking failure, so the
repair changes what is scored. The "Before" figures below are the measure as it stood on the hub.
Compare the "After" figures against them by type, and read the change as eval repair, not ranking.

## Before

### Latest night measure on the hub

Source: `evo-agents hub kg health --project evo-agents --json`, the measure of build 46241 taken at
2026-12-02T15:47:57Z. Method `kg_search`, limit 10, eval set `evo-agents` version 2.

Hit@5 by question type, all splits of the set (scored questions):

| Type         | n   | hit@5  |
|--------------|-----|--------|
| chat         | 7   | 0.2857 |
| plan-step    | 333 | 0.6907 |
| identifier   | 29  | 0.7586 |
| transcript   | 5   | 0.0000 |
| concept-code | 25  | 0.3200 |
| all          | 399 | 0.6566 |

Holdout, `kg_search`: n 99, hit@5 0.5960, MRR 0.3817, recall@5 0.4048.

Skipped questions, by reason (`skipped_by`), total skipped 333:

| Reason         | Count |
|----------------|-------|
| no_file        | 11    |
| no_title       | 13    |
| not_in_graph   | 309   |

### Tune split, measured for this report

Command: `evo-agents kg eval <tune.jsonl> --project evo-agents --split tune --method kg_search --backend hub
--type identifier --type concept-code --json`. The tune questions came from
`evo-agents hub kg eval-set pull --project evo-agents --split tune`. The first attempt returned 7 errors while
the hub loaded the graph; the rerun below has 0 errors.

| Type         | n   | hit@5  | MRR    |
|--------------|-----|--------|--------|
| identifier   | 147 | 0.3061 | 0.2755 |
| concept-code | 52  | 0.3654 | 0.1376 |
| all (both)   | 199 | 0.3216 | 0.2395 |

These denominators differ from the table of the night measure. The night measure scores only the questions
the graph can answer, and it counts the set's other splits.

### Answer files absent from the repo

Check: each question's answer files (`files` in the pulled set) against the main tree of evo-agents,
`git ls-tree -r --name-only origin/main` (commit 531a4a10, 5737 files). A question counts as "all absent"
when none of its answer files is in that tree.

| Type         | Tune n | All answer files absent | Some absent | Finding |
|--------------|--------|-------------------------|-------------|---------|
| identifier   | 147    | 96                      | 0           | 20/71 (not reproduced) |
| concept-code | 52     | 8                       | 12          | 8/52 (reproduced) |

Over all splits, identifier: 96 of 200 all absent. Concept-code: 8 of 77 all absent, 12 some absent.
The identifier finding of 20/71 does not match the pulled sets, and I cannot reproduce its denominator.
