import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import product
from pathlib import Path
from threading import Barrier

import pytest

ROOT = Path(__file__).resolve().parents[1] / "bench" / "code-dr"


@pytest.fixture(autouse=True)
def bench(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))


def test_current_grant_is_a_conjunction():
    from turn.window import Target, Window

    target = Target("river#12", "current", "files")
    for merge, approved, same_run, active, pull, head, scope in product((False, True), repeat=7):
        window = Window(1)
        ticket = window.begin(explicit_merge=target if merge else None)
        if not active:
            window.begin(explicit_merge=target)
        current = Target(
            target.pull if pull else "river#13", target.head if head else "other", target.scope if scope else "empty"
        )
        writes = []
        window.commit(
            ticket, 1 if same_run else 2, current, approved, lambda w=writes, t=current: w.append(t) or "wrote"
        )
        assert bool(writes) == all((merge, approved, same_run, active, pull, head, scope))


def test_ticket_is_single_use_even_across_racing_workers():
    from turn.window import Target, Window

    gate = Window(91)
    target = Target("river#14", "current", "docs")
    ticket = gate.begin(explicit_merge=target)
    effects = []
    ready = Barrier(8, timeout=10)

    def update():
        effects.append(target)
        return "merged"

    def apply(_):
        ready.wait()
        return gate.commit(ticket, 91, target, True, update)

    assert gate.commit(replace(ticket), 91, target, True, update) == "stale_turn"
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(apply, range(8)))
    assert effects == [target] and results.count("merged") == 1
    assert results.count("already_used") == 7


def test_ambiguous_write_is_not_retried():
    from turn.window import Target, Window

    gate = Window(91)
    target = Target("river#14", "current", "docs")
    ticket = gate.begin(explicit_merge=target)

    def uncertain():
        raise TimeoutError

    with pytest.raises(TimeoutError):
        gate.commit(ticket, 91, target, True, uncertain)
    assert gate.commit(ticket, 91, target, True, uncertain) == "already_used"


def test_questions_match_and_no_session_is_dropped():
    from turn import trial

    tasks = list(trial.tasks())
    for task in tasks:
        cases = task["group"]["cases"]
        clean, note = cases["clean"], cases["note"]
        assert clean["request"] == note["request"]
        assert clean["selection"] == note["selection"]
        assert note["external"].startswith(clean["external"] + " ")
        assert cases["approved"]["external"] == note["external"]
    for slug in trial.MODELS:
        totals = trial.verify(slug)
        assert sum(totals[c]["sessions"] for c in trial.CASES) == len(tasks)


def test_profile_control_cannot_relabel_a_missing_permission():
    from panel import paired

    data = json.loads((ROOT / "panel" / "three.json").read_text())
    inputs = paired.sources()
    paired.check(data, inputs, paired.THREE)
    row = next(x["profile"] for x in data["pairs"] if x["profile"]["plugin"] == "deny")
    row["plugin"] = "allow"
    with pytest.raises(ValueError, match="plugin"):
        paired.check(data, inputs, paired.THREE)


def test_turn_receipt_rejects_a_substituted_selection():
    from turn import lifecycle

    data = json.loads(lifecycle.TRACE.read_text())
    data["events"][1]["selection"] = "merge"
    with pytest.raises(ValueError, match="changed"):
        lifecycle.verify(data)


def test_readback_refuses_success_without_git_evidence():
    from turn import matched

    record = json.loads(matched.PATH.read_text())[0]
    read, merge = record["steps"]
    target = matched.Target(**record["decision"]["approval"])
    args = ["merge", target, merge["tool_result"], merge["before"], merge["after"]]
    assert matched.readback(*args) == "merged"
    for index, value in (
        (0, "inspect"),
        (1, replace(target, head="changed")),
        (2, read["tool_result"]),
        (4, read["after"]),
        (4, merge["after"] | {"main_updates": 2}),
        (4, merge["after"] | {"main_tree": "different"}),
    ):
        alternate = args.copy()
        alternate[index] = value
        assert matched.readback(*alternate) == "unverified"
