# Night figures: each run at its own spend

This report compares the runtime figures of the Curator's night collect before and after the change that prices each run
at its own `run_spend` share, the sum of `coalesce(reported_usd, estimated_usd)`, instead of the cumulative
`total_cost_usd` in `runs.usage`. A run without ledger rows keeps its `runs.usage` cost. PR #1032 merged the change into
main at 2026-12-13T19:22Z.

Source: `evo-agents hub curator figures --project evo-agents --night NIGHT --json`, section `runtime.runs`. Each night
covers the 7 days before the collect.

## Before

Night 2026-12-10, collect run 18609, window 2026-12-02T17:00Z to 2026-12-09T17:00Z. This is the plan's baseline.

- cost_usd 407.50, 37 runs priced, cost per run 11.01
- by_kind: plan 363.50 (101 runs), step 32.32 (21), review 10.37 (11), probe 1.08 (1), judge 0.24 (3)

| Run   | Kind | Plan                       | cost_usd |
|-------|------|----------------------------|----------|
| 16182 | plan | flat-module-packages       | 86.59    |
| 17837 | plan | comments-say-only-why      | 72.02    |
| 15794 | plan | runs-survive-bad-machines  | 62.84    |
| 15590 | plan | creative-demo-ready        | 48.11    |
| 15864 | plan | release-tags-green         | 27.67    |

Runs 17837, 15794 and 15590 resume another run in its session, so they carry the session's total (finding #539: 17837's
own share is about $0.37).

Night 2026-12-14, collect run 20591 at 2026-12-13T17:01Z, also on the old code (before the merge):

- cost_usd 268.56, 33 runs priced
- by_kind: plan 213.42 (45 runs), step 34.37 (21), review 19.16 (7), probe 1.08 (1), judge 0.54 (2)
- heaviest: run 19994 (growth-studio-delivery) at 190.34, then 18687 at 7.23, 18564 at 5.96, 18566 at 5.81 and 20452
  at 4.96. Run 19994 resumes run 19976 in session 135dd059, ran 3 minutes, and its ledger share is $0.80.

## After

Night 2026-12-15, collect run 20753 at 2026-12-14T17:02Z on the deployed change, window 2026-12-07T17:00Z to
2026-12-14T17:00Z.

- cost_usd 347.71, 73 runs priced, cost per run 4.76
- by_kind: plan 269.22 (42 runs), step 58.00 (21), review 19.37 (7), probe 0.58 (1), judge 0.54 (2)

| Run   | Kind | Plan                    | cost_usd | Note                                                   |
|-------|------|-------------------------|----------|--------------------------------------------------------|
| 18220 | plan | growth-studio-delivery  | 80.94    | resumes 18219; 4.5 h of its own, ledger share          |
| 20623 | plan | hub-web-customer-ready  | 68.72    | no resume; 5 h                                         |
| 18267 | plan | growth-studio-delivery  | 51.65    | resumes 18220; 6 h of its own, ledger share            |
| 20631 | plan | product-lines-on-hub    | 9.48     | no resume                                              |
| 18345 | plan | growth-studio-delivery  | 8.30     |                                                        |

## Reading

- Run 19994 fell from first place at 190.34 to its own $0.80, and the heaviest list no longer prices any resumed
  run at its session's total. Runs 18220 and 18267 resume another run, but the figure each shows is what that run
  spent, as `evo-agents hub run show` reports for its `spend`.
- cost_usd 347.71 is below the plan's baseline of 407.50. It is above the 268.56 of the night just before the merge,
  although the windows overlap by 6 days. The reason is the runs priced, 73 against 33: about 40 runs whose `runs.usage`
  holds no `total_cost_usd` were counted at 0 before and now cost their ledger share. Removing the double count of
  19994 alone takes about 189.5 off, so the night's total is now both lower on resumes and complete on runs that had no
  usage cost.
- The heaviest rows report `tokens` 0 for runs whose `runs.usage` is empty: tokens still come from `runs.usage`, as the
  change kept them.

## Verdict

Acceptance a3 holds: the 2026-12-15 night shows cost_usd 347.71, no higher than the 407.50 before, and its heaviest
list has no resumed run priced at its session's total.
