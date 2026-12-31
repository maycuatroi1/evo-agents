from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from evo_agents.cli import main
from evo_agents.hub.cli import base
from evo_agents.hub.cli.run import watch as watching
from evo_agents.hub.cli.run.watch import EXIT_NO_CHANGE, Clock, watch
from evo_agents.hub.client import HubError, Unreachable

PROJECT = "demo"


class FakeHub:
    url = "https://hub.example.org"

    def __init__(self, *looks):
        self.looks = list(looks)
        self.index = 0
        self.calls = []

    def _current(self):
        return self.looks[min(self.index, len(self.looks) - 1)]

    def call(self, method, path, body=None):
        self.calls.append((method, path))
        current = self._current()
        if isinstance(current, Exception):
            raise current
        if "/runs/" in path:
            return {"state": current["runs"][int(path.rsplit("/", 1)[1])]}
        if "/decisions?" in path:
            return {"decisions": current.get("decisions", []), "total": 0, "limit": 200, "offset": 0}
        plan = path.rsplit("/", 1)[1]
        steps = [{"id": int(key), "status": status} for key, status in current["plans"][plan].items()]
        return {"body": {"steps": steps}}

    def next_look(self):
        self.index += 1


class FakeClock(Clock):
    def __init__(self, hub: FakeHub):
        self.now = 0.0
        self.slept = []
        self.hub = hub
        super().__init__(monotonic=lambda: self.now, sleep=self._sleep, wall=self._wall)

    def _sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds
        self.hub.next_look()

    def _wall(self):
        return datetime(2026, 11, 7, 9, 0, tzinfo=UTC) + timedelta(seconds=self.now)


def run_watch(hub, runs=(), plans=None, **options):
    lines, notes = [], []
    clock = FakeClock(hub)
    code = watch(
        hub,
        PROJECT,
        tuple(runs),
        plans or {},
        clock=clock,
        out=lines.append,
        warn=notes.append,
        **options,
    )
    return SimpleNamespace(code=code, lines=lines, notes=notes, slept=clock.slept)


def decision(decision_id, category="question", run_id=7):
    return {"id": decision_id, "category": category, "run_id": run_id, "question": "Merge it now?"}


def thread(count, question_id=1, newer="wait"):
    ids = range(question_id + count - 1, question_id - 1, -1)
    return [decision(i, "question" if i == question_id else newer) for i in ids]


def shown(total):
    return {"runs": {}, "decisions": thread(total)[:200]}


@pytest.mark.parametrize("total", [199, 200, 201, 250])
def test_a_question_pushed_off_or_back_onto_a_page_keeps_the_page_wording(total):
    more = run_watch(FakeHub(shown(total), shown(total + 1)), minutes=3)
    fewer = run_watch(FakeHub(shown(total + 1), shown(total)), minutes=3)
    assert not any("closed" in line or " opened " in line for line in more.lines + fewer.lines)
    if total == 199:
        assert "  decision #1 closed" not in more.lines
        assert more.code == EXIT_NO_CHANGE
    if total == 200:
        assert "  decision #1 no longer seen on the page" in more.lines
        assert "  decision #1 newly seen on the page (run #7): Merge it now?" in fewer.lines
    if total > 200:
        assert more.code == fewer.code == EXIT_NO_CHANGE


def test_one_more_wait_over_a_full_page_says_no_longer_seen_not_closed():
    first = {"runs": {}, "decisions": thread(200)}
    after = {"runs": {}, "decisions": thread(201)[:200]}
    result = run_watch(FakeHub(first, after), minutes=3)
    assert result.code == 0
    assert "  decision #1 no longer seen on the page" in result.lines
    assert not any("closed" in line for line in result.lines)
    assert "Now: 0 open decision(s) seen on a full page of 200, more may exist." in result.lines[-1]


def test_one_wait_less_over_a_full_page_says_newly_seen_not_opened():
    first = {"runs": {}, "decisions": thread(201)[:200]}
    after = {"runs": {}, "decisions": thread(200)}
    result = run_watch(FakeHub(first, after), minutes=3)
    assert "  decision #1 newly seen on the page (run #7): Merge it now?" in result.lines
    assert not any(" opened " in line for line in result.lines)


def test_a_full_page_summary_names_the_count_seen_and_that_more_may_exist():
    full = {"runs": {}, "decisions": thread(200, question_id=2, newer="question")}
    result = run_watch(FakeHub(full), minutes=1)
    assert "200 open decision(s) seen on a full page of 200, more may exist (" in result.lines[0]
    assert "No change" in result.lines[-1]
    assert "seen on a full page of 200, more may exist" in result.lines[-1]


def waits(total):
    return {"runs": {}, "decisions": [decision(i, "wait") for i in range(total + 1, 1, -1)][:200]}


@pytest.mark.parametrize("before,after", [(201, 199), (199, 201), (201, 201), (200, 200)])
def test_a_timeout_with_a_full_page_in_either_look_says_the_scope_may_be_missing(before, after):
    result = run_watch(FakeHub(waits(before), waits(after)), minutes=3)
    assert result.code == EXIT_NO_CHANGE
    assert result.lines[-1].startswith("No change seen in 3 min, at 09:03 UTC, in the decisions observed: ")
    assert "decisions past it may be missing" in result.lines[-1]


def test_a_timeout_with_two_short_pages_keeps_the_old_line():
    result = run_watch(FakeHub(waits(198), waits(199)), minutes=2)
    assert result.lines[-1].startswith("No change in 2 min, at 09:02 UTC.")


def test_a_timeout_after_a_full_page_and_a_failed_last_look_stays_unconfirmed():
    hub = FakeHub(waits(201), Unreachable("down"))
    result = run_watch(hub, minutes=2)
    assert result.code == EXIT_NO_CHANGE
    assert result.lines[-1].startswith("Could not confirm the current state")


def test_a_timeout_after_a_full_page_and_a_recovery_says_the_scope_may_be_missing():
    hub = FakeHub(waits(201), Unreachable("down"), waits(201))
    result = run_watch(hub, minutes=3)
    assert "decisions past it may be missing" in result.lines[-1]


def test_a_page_of_199_keeps_the_old_wording():
    first = {"runs": {}, "decisions": thread(199)}
    after = {"runs": {}, "decisions": thread(200)[:199]}
    result = run_watch(FakeHub(first, after), minutes=3)
    assert "  decision #1 closed" in result.lines
    assert "full page" not in result.lines[-1]


def test_a_real_change_inside_a_full_page_is_still_opened_or_closed():
    rows = thread(200, question_id=10, newer="question")
    first = {"runs": {}, "decisions": rows}
    newer = {"runs": {}, "decisions": [decision(500)] + rows[1:]}
    result = run_watch(FakeHub(first, newer), minutes=3)
    assert "  decision #500 opened (run #7): Merge it now?" in result.lines
    assert "  decision #209 closed" in result.lines
    gone = {"runs": {}, "decisions": [row for row in rows if row["id"] != 150] + [decision(9, "question")]}
    result = run_watch(FakeHub(first, gone), minutes=3)
    assert "  decision #150 closed" in result.lines


def test_a_page_of_only_waits_is_full_and_says_so():
    first = {"runs": {}, "decisions": thread(200, question_id=1, newer="wait")[:199] + [decision(1, "wait")]}
    result = run_watch(FakeHub(first), minutes=1)
    assert "0 open decision(s) seen on a full page of 200, more may exist." in result.lines[0]


def test_a_full_page_after_an_error_is_compared_with_the_page_before():
    first = {"runs": {}, "decisions": thread(200)}
    after = {"runs": {}, "decisions": thread(201)[:200]}
    hub = FakeHub(first, Unreachable("down"), after)
    result = run_watch(hub, minutes=4)
    assert result.notes == [
        "note: the hub did not answer (down); looking again every 60 s",
        "note: the hub answers again",
    ]
    assert "  decision #1 no longer seen on the page" in result.lines


def test_a_run_in_another_state_wakes_the_watch_and_says_what_changed():
    hub = FakeHub(
        {"runs": {7: "running", 8: "parked"}}, {"runs": {7: "running", 8: "parked"}}, {"runs": {7: "done", 8: "parked"}}
    )
    result = run_watch(hub, runs=(7, 8), every=60)
    assert result.code == 0
    assert result.slept == [60, 60]
    assert result.lines[0].startswith("Watching until 15:00 UTC, a look every 60 s: run #7 running; run #8 parked")
    assert result.lines[1] == "Changed at 09:02 UTC, after 2 min:"
    assert result.lines[2] == "  run #7: running -> done"
    assert result.lines[3] == "Now: run #7 done; run #8 parked; 0 open decision(s)."


def test_with_state_only_those_states_wake_it():
    hub = FakeHub({"runs": {7: "running"}}, {"runs": {7: "waiting"}}, {"runs": {7: "parked"}}, {"runs": {7: "failed"}})
    result = run_watch(hub, runs=(7,), wanted=frozenset({"done", "failed"}))
    assert result.code == 0 and len(result.slept) == 3
    assert "  run #7: running -> failed" in result.lines


def test_a_decision_that_opens_or_closes_wakes_it_but_a_runs_own_wait_does_not():
    first = {"runs": {}, "decisions": [decision(5)]}
    waits = {"runs": {}, "decisions": [decision(5), decision(9, "wait")]}
    asked = {"runs": {}, "decisions": [decision(11)]}
    result = run_watch(FakeHub(first, waits, asked))
    assert result.code == 0 and len(result.slept) == 2
    assert "  decision #11 opened (run #7): Merge it now?" in result.lines
    assert "  decision #5 closed" in result.lines


def test_without_decisions_none_is_read_and_none_wakes_it():
    hub = FakeHub({"runs": {7: "running"}}, {"runs": {7: "running"}, "decisions": [decision(3)]})
    result = run_watch(hub, runs=(7,), decisions=False, minutes=3)
    assert result.code == EXIT_NO_CHANGE
    assert not any("/decisions" in path for _, path in hub.calls)
    assert "open decision" not in result.lines[-1]


def test_a_plans_steps_wake_it_when_blocked_named_or_all_closed():
    def plan(*statuses):
        return {"runs": {}, "plans": {"rollout": {str(i + 1): s for i, s in enumerate(statuses)}}}

    progress = run_watch(
        FakeHub(plan("done", "pending", "pending"), plan("done", "done", "in_progress")),
        plans={"rollout": ("3",)},
        minutes=2,
    )
    assert progress.code == 0 and "  plan rollout: step 3 pending -> in_progress" in progress.lines
    unnamed = run_watch(
        FakeHub(plan("done", "pending", "pending"), plan("done", "done", "pending")), plans={"rollout": ()}, minutes=2
    )
    assert unnamed.code == EXIT_NO_CHANGE
    blocked = run_watch(FakeHub(plan("done", "pending"), plan("done", "blocked")), plans={"rollout": ()})
    assert "  plan rollout: step 2 pending -> blocked" in blocked.lines
    closed = run_watch(FakeHub(plan("done", "in_progress"), plan("done", "done")), plans={"rollout": ()})
    assert closed.lines[1:3] == ["Changed at 09:01 UTC, after 1 min:", "  plan rollout: every step is closed"]


def test_a_step_named_that_the_plan_does_not_have_is_an_error():
    hub = FakeHub({"runs": {}, "plans": {"rollout": {"1": "done", "2": "pending"}}})
    with pytest.raises(HubError, match=r"plan rollout has no step 9; its steps: 1, 2"):
        run_watch(hub, plans={"rollout": ("9",)})


def test_a_look_the_hub_could_not_answer_is_skipped_with_one_note():
    hub = FakeHub(
        {"runs": {7: "running"}},
        HubError("Internal Server Error", 500),
        Unreachable("cannot reach hub.example.org"),
        {"runs": {7: "running"}},
        {"runs": {7: "done"}},
    )
    result = run_watch(hub, runs=(7,))
    assert result.code == 0 and "  run #7: running -> done" in result.lines
    assert len(result.notes) == 2
    assert result.notes[0].startswith("note: the hub did not answer (Internal Server Error)")
    assert result.notes[1] == "note: the hub answers again"


class FailingPath(FakeHub):
    def __init__(self, fragment, error, *looks):
        super().__init__(*looks)
        self.fragment, self.error, self.failing = fragment, error, False

    def call(self, method, path, body=None):
        if self.failing and self.fragment in path:
            self.calls.append((method, path))
            raise self.error
        return super().call(method, path, body)

    def next_look(self):
        super().next_look()
        self.failing = self.index >= 2


OUTAGES = [HubError("Too Many Requests", 429), HubError("Service Unavailable", 503), Unreachable("cannot reach hub")]
UNCONFIRMED = (
    "Could not confirm the current state at 09:03 UTC, after 3 min: the hub did not answer the last look. "
    "Last successful read, at 09:01 UTC: "
)


@pytest.mark.parametrize("error", OUTAGES, ids=["429", "503", "connection"])
def test_a_deadline_after_a_failed_look_says_the_state_is_unconfirmed(error):
    hub = FakeHub({"runs": {7: "running"}}, {"runs": {7: "running"}}, error, error)
    result = run_watch(hub, runs=(7,), minutes=3, every=60)
    assert result.code == EXIT_NO_CHANGE
    assert result.lines[-1] == UNCONFIRMED + "run #7 running; 0 open decision(s)."
    assert not any("Now:" in line or "No change" in line for line in result.lines)
    assert len(result.notes) == 1 and result.notes[0].startswith("note: the hub did not answer")


def test_a_decisions_read_that_fails_leaves_the_state_unconfirmed():
    error = HubError("Service Unavailable", 503)
    hub = FailingPath("/decisions?", error, {"runs": {7: "running"}})
    result = run_watch(hub, runs=(7,), minutes=3, every=60)
    assert result.code == EXIT_NO_CHANGE
    assert result.lines[-1] == UNCONFIRMED + "run #7 running; 0 open decision(s)."
    assert ("GET", "/v1/projects/demo/runs/7") in hub.calls[-2:]


def test_with_state_a_deadline_after_a_failed_look_is_unconfirmed_too():
    error = HubError("Too Many Requests", 429)
    result = run_watch(
        FakeHub({"runs": {7: "running"}}, {"runs": {7: "waiting"}}, error),
        runs=(7,),
        wanted=frozenset({"done"}),
        minutes=3,
        every=60,
    )
    assert result.code == EXIT_NO_CHANGE
    assert result.lines[-1] == UNCONFIRMED + "run #7 waiting; 0 open decision(s)."


def test_without_decisions_an_unconfirmed_state_names_none():
    error = HubError("Service Unavailable", 503)
    result = run_watch(
        FakeHub({"runs": {7: "running"}}, {"runs": {7: "running"}}, error, error),
        runs=(7,),
        decisions=False,
        minutes=3,
        every=60,
    )
    assert result.lines[-1] == UNCONFIRMED + "run #7 running."


def test_a_plan_state_is_unconfirmed_when_the_last_look_failed():
    error = HubError("Service Unavailable", 503)
    plan = {"runs": {}, "plans": {"rollout": {"1": "done", "2": "pending"}}}
    result = run_watch(FakeHub(plan, plan, error, error), plans={"rollout": ()}, minutes=3, every=60)
    assert result.code == EXIT_NO_CHANGE
    assert result.lines[-1] == UNCONFIRMED + "0 open decision(s); plan rollout 1/2 closed."


def test_a_last_wait_shorter_than_every_still_reports_the_last_successful_read():
    error = HubError("Service Unavailable", 503)
    result = run_watch(FakeHub({"runs": {7: "running"}}, error), runs=(7,), minutes=1, every=45)
    assert result.slept == [45, 15]
    assert result.lines[-1] == (
        "Could not confirm the current state at 09:01 UTC, after 1 min: the hub did not answer the last look. "
        "Last successful read, at 09:00 UTC: run #7 running; 0 open decision(s)."
    )


def test_a_recovered_look_before_the_deadline_gives_the_usual_line():
    error = HubError("Service Unavailable", 503)
    hub = FakeHub({"runs": {7: "running"}}, error, {"runs": {7: "running"}})
    result = run_watch(hub, runs=(7,), minutes=2, every=60)
    assert result.lines[-1] == "No change in 2 min, at 09:02 UTC. Now: run #7 running; 0 open decision(s)."
    assert result.notes[-1] == "note: the hub answers again"


def test_a_failed_look_never_hides_a_change_found_earlier():
    error = HubError("Service Unavailable", 503)
    hub = FakeHub({"runs": {7: "running"}}, {"runs": {7: "done"}}, error)
    result = run_watch(hub, runs=(7,), minutes=3, every=60)
    assert result.code == 0 and result.lines[-1].startswith("Now: run #7 done")


def test_no_first_look_ever_still_raises():
    error = HubError("Service Unavailable", 503)
    with pytest.raises(HubError, match="did not answer a first look in 1 min"):
        run_watch(FakeHub(error), runs=(7,), minutes=1, every=60)


def test_a_refusal_ends_the_watch():
    hub = FakeHub({"runs": {7: "running"}}, HubError("no such run", 403))
    with pytest.raises(HubError, match="no such run"):
        run_watch(hub, runs=(7,))


def test_with_no_change_it_looks_last_at_the_deadline_and_exits_no_change():
    result = run_watch(FakeHub({"runs": {7: "running"}}), runs=(7,), minutes=1, every=45)
    assert result.code == EXIT_NO_CHANGE
    assert result.slept == [45, 15]
    assert result.lines[-1] == "No change in 1 min, at 09:01 UTC. Now: run #7 running; 0 open decision(s)."


DONE_OR_FAILED = frozenset({"done", "failed"})


def test_a_run_that_parked_outside_the_filter_is_named_at_the_timeout():
    hub = FakeHub({"runs": {7: "running"}}, {"runs": {7: "parked"}})
    result = run_watch(hub, runs=(7,), wanted=DONE_OR_FAILED, decisions=False, minutes=2)
    assert result.code == EXIT_NO_CHANGE
    assert result.lines[-1] == (
        "No change seen in 2 min, at 09:02 UTC, run #7 changed state outside --state "
        "(first read running, later seen parked). Now: run #7 parked."
    )


def test_a_change_outside_the_filter_that_reverted_is_still_named():
    hub = FakeHub({"runs": {7: "running"}}, {"runs": {7: "parked"}}, {"runs": {7: "running"}})
    result = run_watch(hub, runs=(7,), wanted=DONE_OR_FAILED, decisions=False, minutes=2)
    assert result.code == EXIT_NO_CHANGE
    assert "run #7 changed state outside --state (first read running, later seen parked)" in result.lines[-1]
    assert result.lines[-1].endswith("Now: run #7 running.")


def test_only_the_run_that_changed_is_named_and_each_state_once():
    quiet = {7: "running", 8: "running"}
    hub = FakeHub(
        {"runs": quiet},
        {"runs": {7: "running", 8: "parked"}},
        {"runs": {7: "running", 8: "waiting"}},
        {"runs": {7: "running", 8: "parked"}},
    )
    result = run_watch(hub, runs=(7, 8), wanted=DONE_OR_FAILED, decisions=False, minutes=3)
    assert "run #8 changed state outside --state (first read running, later seen parked, waiting)" in result.lines[-1]
    assert "run #7 changed" not in result.lines[-1]


def test_a_change_outside_the_filter_is_not_reported_when_nothing_changed():
    hub = FakeHub({"runs": {7: "running"}})
    result = run_watch(hub, runs=(7,), wanted=DONE_OR_FAILED, decisions=False, minutes=2)
    assert result.lines[-1] == "No change in 2 min, at 09:02 UTC. Now: run #7 running."


def test_a_failed_last_look_after_a_change_outside_the_filter_stays_unconfirmed():
    hub = FakeHub({"runs": {7: "running"}}, {"runs": {7: "parked"}}, Unreachable("down"))
    result = run_watch(hub, runs=(7,), wanted=DONE_OR_FAILED, decisions=False, minutes=2)
    assert result.lines[-1].startswith("Could not confirm the current state")
    assert "outside" not in result.lines[-1]


def test_an_error_then_recovery_keeps_the_change_seen_before_it():
    hub = FakeHub({"runs": {7: "running"}}, {"runs": {7: "parked"}}, Unreachable("down"), {"runs": {7: "running"}})
    result = run_watch(hub, runs=(7,), wanted=DONE_OR_FAILED, decisions=False, minutes=3)
    assert "run #7 changed state outside --state" in result.lines[-1]


def test_a_full_page_on_a_middle_read_is_not_lost():
    short, full = waits(150), waits(250)
    result = run_watch(FakeHub(short, full, short), minutes=3)
    assert result.code == EXIT_NO_CHANGE
    assert "decisions past it may be missing" in result.lines[-1]


@pytest.mark.parametrize("total,warned", [(199, False), (200, True), (201, True)])
def test_a_middle_page_of_199_200_201_waits_warns_from_200(total, warned):
    short = waits(150)
    result = run_watch(FakeHub(short, waits(total), short), minutes=3)
    assert ("decisions past it may be missing" in result.lines[-1]) is warned


def test_a_full_page_and_a_change_outside_the_filter_are_both_said():
    full = {"runs": {7: "running"}, "decisions": waits(250)["decisions"]}
    parked = {"runs": {7: "parked"}, "decisions": waits(150)["decisions"]}
    result = run_watch(FakeHub(full, parked), runs=(7,), wanted=DONE_OR_FAILED, minutes=2)
    line = result.lines[-1]
    assert "run #7 changed state outside --state" in line
    assert "a read was a full page of 200" in line
    assert result.code == EXIT_NO_CHANGE


def test_a_real_decision_wakes_the_watch_even_after_a_change_outside_the_filter():
    hub = FakeHub(
        {"runs": {7: "running"}, "decisions": []},
        {"runs": {7: "parked"}, "decisions": []},
        {"runs": {7: "parked"}, "decisions": [decision(4)]},
    )
    result = run_watch(hub, runs=(7,), wanted=DONE_OR_FAILED)
    assert result.code == 0
    assert "  decision #4 opened (run #7): Merge it now?" in result.lines


def test_a_plan_target_with_a_run_outside_the_filter_names_the_run():
    plans = {"demo": {"1": "pending"}}
    hub = FakeHub({"runs": {7: "running"}, "plans": plans}, {"runs": {7: "parked"}, "plans": plans})
    result = run_watch(hub, runs=(7,), plans={"demo": ()}, wanted=DONE_OR_FAILED, decisions=False, minutes=2)
    assert result.code == EXIT_NO_CHANGE
    assert "run #7 changed state outside --state" in result.lines[-1]
    assert "plan demo 0/1 closed" in result.lines[-1]


def test_the_number_of_reads_is_unchanged_by_the_report():
    hub = FakeHub({"runs": {7: "running"}}, {"runs": {7: "parked"}})
    run_watch(hub, runs=(7,), wanted=DONE_OR_FAILED, decisions=False, minutes=2)
    assert len(hub.calls) == 3


def test_runs_that_have_all_ended_leave_nothing_to_wait_for():
    result = run_watch(FakeHub({"runs": {7: "done", 8: "cancelled"}}), runs=(7, 8))
    assert result.code == 0 and result.slept == []
    assert result.lines == ["Nothing left to wait for: run #7 done; run #8 cancelled; 0 open decision(s)."]


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))


def cli(monkeypatch, capsys, *args):
    code = main(["hub", "run", "watch", *args])
    out, err = capsys.readouterr()
    return SimpleNamespace(code=code, out=out, err=err)


@pytest.mark.parametrize(
    ("args", "problem"),
    [
        (("--no-decisions", "--project", PROJECT), "nothing to watch"),
        (("7", "--every", "5", "--project", PROJECT), "--every takes 15 seconds or more"),
        (("7", "--for", "0", "--project", PROJECT), "--for takes 1 to"),
    ],
)
def test_usage_errors(monkeypatch, capsys, args, problem):
    result = cli(monkeypatch, capsys, *args)
    assert result.code == 2 and problem in result.err


def test_the_command_reads_runs_decisions_and_plans_of_the_project(monkeypatch, capsys):
    hub = FakeHub(
        {"runs": {7: "done"}, "plans": {"rollout": {"1": "pending"}}},
        {"runs": {7: "done"}, "plans": {"rollout": {"1": "done"}}},
    )
    monkeypatch.setattr(base, "signed_in", lambda: (hub, None))
    monkeypatch.setattr(watching, "Clock", lambda: FakeClock(hub))
    result = cli(monkeypatch, capsys, "7", "7", "--plan", "rollout:1", "--plan", "rollout", "--project", PROJECT)
    assert result.code == 0, result.err
    assert hub.calls[:3] == [
        ("GET", "/v1/projects/demo/runs/7"),
        ("GET", "/v1/projects/demo/decisions?state=open&limit=200"),
        ("GET", "/v1/projects/demo/plans/rollout"),
    ]
    assert "  plan rollout: step 1 pending -> done" in result.out
    assert cli(monkeypatch, capsys, "--plan", "rollout:", "--project", PROJECT).code == 1
