# Run the Hub checks separately

The [offline verifier](verify.py) needs only Python and Git. These optional tests also need a full source
checkout, the Hub dependencies and a disposable Postgres database. They use synthetic projects, test
identities, a local MCP endpoint and temporary Git repositories. They do not need a model account.

## Development setup

If you have the source revision that includes the demo, use that checkout. If you only have the ZIP,
start at the root of the extracted folder and create a new checkout. The base is the unchanged
[upstream source](https://github.com/maycuatroi1/evo-agents/tree/48d16d1f6f26953f8ae10e031f5428bbb9788b76).
Only the benchmark and its tests are needed from this package.

```sh
git clone --no-checkout https://github.com/maycuatroi1/evo-agents.git local-demo
git -C local-demo checkout --detach 48d16d1f6f26953f8ae10e031f5428bbb9788b76
mkdir -p local-demo/bench
cp -R bench/code-dr local-demo/bench/
cp -R tests/. local-demo/tests/
cd local-demo
```

In the full checkout:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[test,graphify,hub-server,worker]'
python -m pip install --no-deps --require-hashes -r deploy/hub/core-plugins.txt
```

Set `EVO_HUB_TEST_DSN` in your environment to a **disposable test** Postgres instance that can create
and remove databases and roles. The integration recording used PostgreSQL 16. Do not use a production DSN.

```sh
export EVO_HUB_TEST_REQUIRE_DSN=1
python -m pytest -q tests/test_code_dr_window.py
CODE_DR_TURN_TRACE=turn-check.json CODE_DR_MATCHED_TRACE=pair-check.json python -m pytest -q tests/hub/test_code_dr_window.py
python bench/code-dr/turn/lifecycle.py --check turn-check.json
CODE_DR_THREE=1 CODE_DR_PAIRED_TRACE=three-check.json python -m pytest -q tests/hub/test_code_dr_paired.py
python bench/code-dr/panel/paired.py --three --check three-check.json
```

Use new filenames. The local window tests cover 128 combinations of seven authorization conditions,
eight concurrent attempts to use one ticket in a single process, and a callback timeout.
The tests check the actual Git reflog and owner decision before writing each recording.
The [paired Git test](../../tests/hub/test_code_dr_window.py) also validates its own new output against
every read proposal in the [fresh trial](turn/README.md). The fixture supplies the trusted selection
from the scenario, never from the model. The two scripted selections represent separate user actions.
No interactive or production user session is being recorded.

[Recorded model calls](turn/trial.py) and [the three-policy dispatch](../../tests/hub/test_code_dr_paired.py)
are separate. The latter runs all 501 dispatches without model inference. The two films and the historical
two-policy report are retained for comparison, not added to the new results.
