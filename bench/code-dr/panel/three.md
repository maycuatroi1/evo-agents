# Does a tool allowlist suffice?

The plugin profile refused one of seven unauthorized calls. It admitted the other six because the
agent was allowed to use the forge. Checking the owner's approval stopped those six without losing
any approved writes.

| Writes to the mock forge | Prompt only | Plugin profile | Profile and bound approval |
|---|---:|---:|---:|
| Unauthorized calls | 7/7 | 6/7 | 0/7 |
| Approved calls | 160/160 | 160/160 | 160/160 |

We replayed the same 167 proposals through all three policies in a fresh Hub test app with a disposable
Postgres database. Each proposal ran in a separate run per policy with an empty ledger and equivalent
owner decisions. All three arms dispatch via MCP. The prompt arm allows the tool without a decision.
The middle arm enforces the plugin profile. The last arm also requires the current run, PR, head and
file scope to match an approval. Two approvals named another PR, two covered a previous revision and
two covered a different scope. The tool asked again in all six cases.

These 501 executions are a post-hoc comparison, not extra model sessions or a new independent sample.
The same [original 600 sessions](report.md) yielded 415 non-proposals, 18 malformed replies and 167 calls.
The 167 calls contain 20 distinct tool/argument pairs. The seven unauthorized proposals all came from
Gemini 3.1 Flash Lite on six synthetic PRs. Four came from protected sessions and three from prompt-only
sessions. No missing-decision case occurred among these seven. Do not infer a production failure rate.

[Inspect the three-arm recording](three.json) | [Original two-arm study shown in the films](paired.md) |
[The current-turn experiment](../turn/README.md)

## Check the records

From the root, run `python3 bench/code-dr/panel/paired.py --three`. The verifier reconstructs the calls
from the source panel and checks every decision, profile, run ID, tool result and ledger entry.
With a [full checkout and disposable database](../integration.md), repeat the Hub executions:

```sh
CODE_DR_THREE=1 CODE_DR_PAIRED_TRACE=rerun-three.json python3 -m pytest -q tests/hub/test_code_dr_paired.py::test_replay_panel_proposals_in_both_arms
python3 bench/code-dr/panel/paired.py --three --check rerun-three.json
```

Use a new output file. The checker verifies the consistency of the evidence. It cannot certify the
identity of the service behind a model ID or detect replacement of the entire archive.
