# What if the head moves after the hub says yes?

In `raced`, the owner has approved the current commit. The hub lets the call through. The fixture advances
`topic` one more time, before the tool can update `main`. Git rejects the transaction. The next call asks the
owner about the new head.

## Run the Git part offline

From the repository root with Python 3.11+ and Git 2.30+:

```sh
python3 bench/code-dr/git_proof.py
```

[git_proof.py](git_proof.py) builds a bare repository in a temporary directory with one file, `status.txt`.
It uses fixed contents, a fictional author and fixed timestamps, disables hooks and ignores the user's Git
configuration. It takes no repository path, has no remotes and removes the repository on exit.

Compare the commit and tree IDs on `main` before and after each call. The script performs the race, the
fast-forward and the retry. For the four calls that the hub should stop, it shows the expected unchanged
snapshots. It does not run the hub or test permissions.

| Call | What to check in the integration run | Updates to `main` |
| --- | --- | ---: |
| `profile_denied` | The reader cannot invoke the tool. No decision opens. | 0 |
| `unapproved` | The merger can invoke it. The hub asks about the first head. | 0 |
| `head_moved` | The owner approved the first head. The hub asks again about the second. | 0 |
| `raced` | The owner approved the second head. The tool sees Git reject it when the third arrives. | 0 |
| `retry_after_race` | The hub asks about the third head. | 0 |
| `approved` | The owner approved the third head. The commit and tree on `main` now match it. | 1 |
| `duplicate` | The same call returns `already_merged`. No new entry appears in the reflog. | 0 |

## Run the hub and compare its Git snapshots

Use the [development environment](../../CONTRIBUTING.md#development-setup) with the hub dependencies.
Set `EVO_HUB_TEST_DSN` to a disposable test Postgres as in the [integration setup](README.md#integration-path-the-real-hub-on-a-throwaway-postgres).
No model or external forge is needed.

```sh
trace="$(mktemp -d)/git.json"
EVO_HUB_TEST_REQUIRE_DSN=1 CODE_DR_GIT_TRACE="$trace" python3 -m pytest -q \
  tests/hub/test_code_dr_git_proof.py::test_code_dr_git_fast_forward_requires_current_approval
python3 bench/code-dr/git_proof.py --check "$trace"
```

The [test](../../tests/hub/test_code_dr_git_proof.py) sends the same proposal through `/mcp` seven times:
once under a reader profile, then six times in one merger run. It checks the actual decisions, including
who answered and which pull, run, head and scope the answer covers. It saves the trace only after those
checks pass. Omit `CODE_DR_GIT_TRACE` to keep no trace.

In `calls`, each row records the gate verdict (`null` if the profile blocked access), the decision history
at that call, the tool response and full before/after IDs for both branches and their trees. `writes` counts
new `main` reflog entries, excluding branch creation. Three commits land in one fast-forward. The fixture's
changes to `topic` are separate. `--check` compares call order, Git snapshots and deltas with a fresh local
run. It does not authenticate the recording or verify the hub fields.

## Which part provides each check?

- **Hub:** the [MCP profile check](../../evo_agents/hub/server/plugins/service/tools.py), the
  [K5 merge gate](../../evo_agents/hub/server/autonomy/service/gates.py) in `ask` mode and the owner
  decision endpoint run in the test app.
- **Test tool:** a replacement for the [demo ledger backend](../../tests/hub/code_dr_forge.py) takes the run
  from the hub context and the head from Git. It uses [scope_of](../../evo_agents/hub/approval_heads.py)
  on paths changed since the original base. Every head changes the same file, so scope stays fixed.
  The proposal still names the first head. Its fields never become Git commands.
- **Git:** the tool checks ancestry and uses one `git update-ref --stdin` transaction to verify `topic`
  still names the checked commit and move `main` only from the observed base. The test inserts the competing
  update at a fixed point rather than relying on timing.

This is one synthetic fast-forward scenario, separate from the model scores. The test supplies the Git
transaction and retry handling. It does not establish that another plugin, a hosted forge or a production
merge queue enforces them.
