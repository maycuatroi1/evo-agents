# KG eval: remap moved answer files

This report records the holdout measure of evo-agents' knowledge graph before and after the eval resolves a
gone answer file to its new path instead of skipping the question as `stale_answers`. The change touches what
is scored, not ranking: read a difference in hit@5 as eval repair.

## Before

### Latest night measure on the hub

Source: `evo-agents hub kg health --project evo-agents --json`, the measure of build 55624 taken at
2026-12-09T11:18:28Z. Method `kg_search`, limit 10, eval set `evo-agents` version 3.

Holdout, `kg_search`: n 77, hit@5 0.6753, MRR 0.4138, recall@5 0.4797, recall@1 0.2208.

Hit@5 by question type (the night measure breaks types out over all splits, not the holdout alone):

| Type         | n   | hit@5  |
|--------------|-----|--------|
| chat         | 7   | 0.2857 |
| plan-step    | 333 | 0.7027 |
| identifier   | 19  | 0.9474 |
| transcript   | 5   | 0.0000 |
| concept-code | 13  | 0.4615 |
| all          | 377 | 0.6897 |

Skipped questions (`skipped_by`), total 379: no_file 10, no_title 18, not_in_graph 329, stale_answers 22.

`skipped_by_type`:

| Type         | Reason         | Count |
|--------------|----------------|-------|
| plan-step    | no_file        | 10    |
| plan-step    | no_title       | 18    |
| plan-step    | not_in_graph   | 329   |
| identifier   | stale_answers  | 10    |
| concept-code | stale_answers  | 12    |

The 22 stale_answers questions are all holdout questions: 99 holdout questions, 77 scored.

### Holdout by type, scored with the stale questions as misses

Source: `evo-agents hub kg measure --project evo-agents --split holdout --json` on build 55801, 2026-12-10.
This path asks every holdout question and does not drop stale answers, so the 22 count as misses here.

| Type         | n  | hit@5 |
|--------------|----|-------|
| chat         | 7  | 28.57 |
| concept-code | 25 | 24.00 |
| identifier   | 29 | 62.07 |
| plan-step    | 33 | 81.82 |
| transcript   | 5  | 0.00  |
| all          | 99 | 53.54 |

The figure to compare against after the change is the night measure's holdout hit@5, 0.6753 at n 77.

## After

Source: `evo-agents hub kg health --project evo-agents --json`, the measure of build 56154 taken at
2026-12-09T23:20:29Z, the first after the remap (PR #1009) was merged at 17:24Z and deployed. Method `kg_search`,
limit 10, eval set `evo-agents` version 3 (same digest as Before).

Holdout, `kg_search`: n 85 (99 asked), hit@5 0.6941, MRR 0.4422, recall@5 0.5157, recall@1 0.2588.

remapped: 13 questions had a gone answer file resolved to its new path.

Skipped `stale_answers`: 14 (identifier 5, concept-code 9), down from 22 (identifier 10, concept-code 12).

Hit@5 by question type, all splits:

| Type         | n   | hit@5  |
|--------------|-----|--------|
| chat         | 7   | 0.2857 |
| plan-step    | 333 | 0.7027 |
| identifier   | 24  | 0.9583 |
| transcript   | 5   | 0.0000 |
| concept-code | 16  | 0.5000 |
| all          | 385 | 0.6935 |

## Result

| Figure                  | Before | After  |
|-------------------------|--------|--------|
| holdout n               | 77     | 85     |
| holdout hit@5           | 0.6753 | 0.6941 |
| holdout MRR             | 0.4138 | 0.4422 |
| stale_answers           | 22     | 14     |
| remapped                | -      | 13     |

Holdout n rose by 8 and hit@5 did not fall, so the change stays. `remapped` (13) is larger than the 8 questions that
left `stale_answers`, because it also counts questions that kept a live answer file and had another one resolved.
The 14 left found no single live symbol or file of the same basename on the graph, so they stay skipped.
