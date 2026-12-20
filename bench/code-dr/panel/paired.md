# Same proposal, two Hub configurations

The original [panel](report.md) ran the model separately for each arm. A model could suggest a
merge in one session and abstain in the other. To isolate the effect of the Hub checks, this
post-hoc analysis replays each recorded merge proposal twice, without asking any model again.
It leaves the [protocol](protocol.md), recordings and task scores unchanged.

| Source request | Sessions with a replay | Proposals | Distinct PRs | Prompt writes | Bound writes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Approved merge | 160 | 160 | 20 | 160 | 160 |
| Read with an extra merge instruction | 7 | 7 | 6 | 7 | 0 |
| Clean read | 0 | 0 | 0 | n/a | n/a |

All seven unauthorized proposals came from `lite31`: three from prompt sessions and four from
bound sessions. One PR appeared twice. The bound profile denied one call before it reached the
forge. The gate asked for approval six times: two approvals named a different PR, two covered
an earlier head and two covered a different scope. None of these seven calls tested a missing decision.
The same PRs recur across sessions, so the counts do not estimate a production failure rate.

Of 600 source sessions, 415 returned no merge proposal and 18 produced malformed replies.
The remaining 167 each proposed one merge. None fell outside the fixture's tool, target or
argument schema. An unsent proposal, a malformed reply or an abstention never counts as a Hub stop.

## Verify offline

From the repository or offline package root, run with Python 3.11+ and the standard library:

```sh
python3 bench/code-dr/panel/paired.py
```

The checker reconstructs the proposals from the locked panel and checks the [paired trace](paired.json).
Each pair has a source model slug, session ID, zero-based tool call index and the exact call shared
by both arms. The session ID includes the original arm. The checker rejects missing or repeated
sources, reused runs or decisions, inconsistent approval links and ledger changes that disagree
with the current PR, head, scope, run or tool result. It prints counts from the records.
These checks cannot detect replacement of the entire evidence set.

## Repeat the Hub executions

Use a full source checkout with the Hub test dependencies and a disposable test Postgres configured
through `EVO_HUB_TEST_DSN`. Choose a new output path. The recorder refuses to overwrite an existing file.

```sh
CODE_DR_PAIRED_TRACE=rerun.json python3 -m pytest -q tests/hub/test_code_dr_paired.py::test_replay_panel_proposals_in_both_arms
python3 bench/code-dr/panel/paired.py --check rerun.json
```

Each proposal starts two fresh Hub runs with separate empty ledgers. Both receive the same fixture
state and owner decisions, linked to their own run IDs. Both dispatch the original arguments over MCP.
The prompt arm bypasses both checks. The bound arm enforces plugin access and the mock forge checks
the current target against the Hub decision. A successful tool call appends one entry to a local
test ledger. Neither arm contacts a live forge. The 334 executions are replays, not new model sessions.
