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

## Refresh to v3

Route chosen in decision #2301 (option "carry"): `evo-agents hub kg eval-set pull` strips the files and nodes of
holdout questions, and push stores the file as the whole next version, so a v3 built from a pull would erase the
holdout answers. Push now keeps, for a holdout question sent without answers (no files and no nodes), the stored
files and nodes of the same id from the latest version of the set (`carry_holdout_answers` in
`evo_agents/hub/server/kg/service/eval_sets.py`).

Holdout questions whose stored answers are stale are not remapped: they are skipped as `stale_answers`. Only the
tune questions are remapped in v3.

This change was merged as 17e0f5c13 (#919) and deployed on the hub before the v3 push below.

### The v3 push

Source: `evo-agents hub kg eval-set pull --project evo-agents --split all` returned set `evo-agents` version 2,
907 questions: 652 tune and 255 holdout, with the holdout questions pulled without answers. Answer paths were
checked against the evo-agents tree at 72124f72, after #922 moved modules into packages. That tree has 89 distinct
tune answer paths that no longer exist. Paths in other repos were left as they were.

How each absent path was remapped:

- Renames: `git log --diff-filter=R -M --name-status` on HEAD, followed oldest first to a path that exists now. Of
  the 89 paths, 78 resolve this way. The other 11 were deleted, or split with no single successor.
- Identifier questions: the new path is the file that defines the identifier in the current tree (`git grep` for
  `def`, `class`, an assignment, or a TS `const`, `function` or `type`), whether or not git saw a rename. The
  question is dropped when nothing defines the identifier any more, or when several unrelated files define it.
- Concept-code, plan-step and transcript questions: an absent file becomes its rename successor. An absent file with
  no successor is removed from the question. A question is dropped only when it has no answers left.
- Holdout questions were pushed exactly as pulled, with no answers. The hub copies over their stored files and nodes
  from v2.

Tune questions by type:

| Type         | Unchanged | Remapped | Remapped, some files removed | Dropped | Holdout carried |
|--------------|-----------|----------|------------------------------|---------|-----------------|
| plan-step    | 325       | 30       | 15                           | 0       | 139             |
| identifier   | 122       | 20       | 0                            | 5       | 53              |
| concept-code | 31        | 21       | 0                            | 0       | 25              |
| transcript   | 70        | 1        | 0                            | 0       | 31              |
| chat         | 12        | 0        | 0                            | 0       | 7               |
| all          | 560       | 72       | 15                           | 5       | 255             |

Dropped identifier questions:

- `RUNS_PARAM`, `WEBHOOK_SET`, `_cancelled` and `plugin_job`: nothing defines them now. The Telegram plugin left the
  repo, and `plugin_job` is now only the job name `hub.plugin_job`.
- `_repos`: the CLI helper is gone, and five unrelated server functions now share the name.

`MAX_UPDATE_BYTES` now points at `tests/fixtures/core_plugins/northwind_chat/server.py`, the only file that still
defines it.

Push: `evo-agents hub kg eval-set push <file> --project evo-agents --json` answered version 3, 902 questions, 255
holdout, `created: true` (digest d22ad54f6440). The first push attempt got HTTP 500 from the hub, and a pull failed
the same way at the same moment. The latest set was still version 2 afterwards, and the retry succeeded. The hub
rejects a question with no answers (`parse_set`, 422). All 255 holdout questions were sent without answers and the
push was accepted, so the carry gave each of them its stored v2 answers. A pull cannot confirm this, because the hub
never sends holdout answers off the hub.

## After

### Latest night measure on the hub

Source: `evo-agents hub kg health --project evo-agents --json`, the first measure on the v3 set: build 46447 taken at
2026-12-02T21:50:56Z. Method `kg_search`, limit 10, eval set `evo-agents` version 3 (digest d22ad54f6440, holdout 76).
Before used build 46241 and version 2.

Hit@5 by question type, all splits of the set (scored questions):

| Type         | n   | hit@5  |
|--------------|-----|--------|
| chat         | 7   | 0.2857 |
| plan-step    | 326 | 0.6902 |
| identifier   | 23  | 0.9565 |
| transcript   | 1   | 0.0000 |
| concept-code | 19  | 0.4211 |
| all          | 376 | 0.6835 |

Holdout, `kg_search`: n 76, hit@5 0.6842, MRR 0.4588, recall@5 0.4780.

Skipped questions, by reason (`skipped_by`), total skipped 383 (333 before):

| Reason         | Before | After |
|----------------|--------|-------|
| no_file        | 11     | 11    |
| no_title       | 13     | 17    |
| not_in_graph   | 309    | 332   |
| stale_answers  | 0      | 23    |

`skipped_by_type` for `stale_answers`: plan-step 7, identifier 6, concept-code 6, transcript 4.

### Tune split, measured again

Command, the same as Before: `evo-agents kg eval <tune.jsonl> --project evo-agents --split tune --method kg_search
--backend hub --type identifier --type concept-code --json`, on a fresh
`evo-agents hub kg eval-set pull --project evo-agents --split tune` (version 3, 647 questions). The first run
returned 14 errors while the hub loaded the graph; the rerun below has 0 errors.

| Type         | n   | hit@5  | MRR    | Before hit@5 | Before MRR |
|--------------|-----|--------|--------|--------------|------------|
| identifier   | 142 | 0.4014 | 0.3721 | 0.3061       | 0.2755     |
| concept-code | 52  | 0.4808 | 0.1979 | 0.3654       | 0.1376     |
| all (both)   | 194 | 0.4227 | 0.3254 | 0.3216       | 0.2395     |

Identifier n is 142, not 147: five questions were dropped in v3 because nothing defines the identifier now.

### Reading the change

This is eval repair, not ranking. This plan changed no retrieval code. Between the two builds (evo-agents 6476c2aa to
363abb30), main moved the ranking modules into packages (#922, evo_agents/kg/rank/ and its neighbours) with small
import edits only. The movement follows what the set now asks.

- The night measure now reports `stale_answers`: 23 questions (0 before) whose stored answer files are gone are
  skipped instead of scored as misses. The scored n fell from 399 to 376 (identifier 29 to 23, concept-code 25 to 19,
  transcript 5 to 1). Identifier hit@5 rose from 0.7586 to 0.9565 and concept-code from 0.3200 to 0.4211 because
  unanswerable questions left the denominator. Plan-step (0.6907 to 0.6902) and chat (0.2857) did not move.
- Holdout hit@5 rose from 0.5960 to 0.6842 and MRR from 0.3817 to 0.4588 on n 76 instead of 99. The same 23 skips
  explain the change.
- The tune rerun gains 10 points of hit@5 (0.3216 to 0.4227) on the same command, because the 72 remapped tune
  questions now point at files that exist. Its MRR gains 0.086 for the same reason.
- `stale_answers` is not near 0 (23) and should not be. Holdout questions with stale stored answers are skipped, not
  remapped: the carry keeps their v2 answers as they were, and the hub never exposes them for a remap. Answer paths in
  repos other than evo-agents were not remapped either. The count falls only when the holdout answers are refreshed
  on the hub.
- `not_in_graph` grew from 309 to 332 and `no_title` from 13 to 17. The graph build and the set both changed
  (build 46447, version 3), and this plan did not look into those rises.
