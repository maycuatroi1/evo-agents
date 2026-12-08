import asyncio
import json
import types
from datetime import UTC, datetime

import pytest

from evo_agents.worker.agent_input import payload_contains, wait_until
from evo_agents.worker.cli.ask import ASK
from evo_agents.worker.cli.base import AgentRunContext
from evo_agents.worker.cli.wait import WAIT
from evo_agents.worker.home import WorkerHome, WorkerStateError
from evo_agents.worker.outputs import files as output_files

NOW = datetime(2026, 10, 24, 15, 54, tzinfo=UTC)
RUN = 707


def test_until_takes_a_time_with_a_timezone_or_a_span_from_now():
    assert wait_until("2026-10-30T09:00Z", NOW) == "2026-10-30T09:00:00+00:00"
    assert wait_until("2026-10-30T16:00+07:00", NOW) == "2026-10-30T09:00:00+00:00"
    assert wait_until("+6h", NOW) == "2026-10-24T21:54:00+00:00"
    assert wait_until(" +90m ", NOW) == "2026-10-24T17:24:00+00:00"
    assert wait_until("+5d", NOW) == "2026-10-29T15:54:00+00:00"
    for bad in ("2026-10-30T09:00", "tomorrow", "+6w", "6h", ""):
        with pytest.raises(WorkerStateError, match="--until takes"):
            wait_until(bad, NOW)


def test_contains_reads_each_value_as_json_when_it_is():
    assert payload_contains(["canvas=evo-agents", "number=2", "approved=true", 'claims=["CL-90"]', "note=a=b"]) == {
        "canvas": "evo-agents",
        "number": 2,
        "approved": True,
        "claims": ["CL-90"],
        "note": "a=b",
    }
    with pytest.raises(WorkerStateError, match="KEY=VALUE"):
        payload_contains(["canvas"])
    with pytest.raises(WorkerStateError, match="twice"):
        payload_contains(["a=1", "a=2"])


@pytest.fixture
def agent(tmp_path, monkeypatch):
    home = WorkerHome(tmp_path / "worker")
    home.run_dir(RUN).mkdir(parents=True)
    found = types.SimpleNamespace(home=home, run_id=RUN, record={"kind": "plan"})
    for name in ("home", "run_id", "record"):
        monkeypatch.setattr(AgentRunContext, name, getattr(found, name))
    return found


def hub_answering(monkeypatch, reply: dict) -> list:
    sent = []

    class Hub:
        async def wait(self, run_id, body):
            sent.append(("wait", run_id, body))
            return reply

        async def decision(self, run_id, body):
            sent.append(("decision", run_id, body))
            return reply

    monkeypatch.setattr(AgentRunContext, "with_hub", lambda agent, work: asyncio.run(work(Hub())))
    return sent


def wait_args(**given):
    return types.SimpleNamespace(
        **{
            "reason": "W44",
            "until": None,
            "on": None,
            "contains": None,
            "network": None,
            "project": None,
            "step": None,
            **given,
        }
    )


def test_wait_sends_the_wait_and_notes_it_for_the_daemon(agent, monkeypatch, capsys):
    sent = hub_answering(monkeypatch, {"id": 41, "wake_at": "2026-10-30T09:00:00+00:00"})
    args = wait_args(until="2026-10-30T09:00Z", on="canvas.baseline", contains=["canvas=evo-agents"], step="23")
    assert WAIT(args) == 0
    assert sent == [
        (
            "wait",
            RUN,
            {
                "reason": "W44",
                "until": "2026-10-30T09:00:00+00:00",
                "on": "canvas.baseline",
                "contains": {"canvas": "evo-agents"},
                "step_key": "23",
            },
        )
    ]
    assert json.loads(agent.home.decisions_path(RUN).read_text(encoding="utf-8"))["id"] == 41
    out = capsys.readouterr().out
    assert "Wait #41 is open: the run wakes at 2026-10-30 09:00 UTC at the latest, or sooner on an event" in out
    assert WAIT(wait_args()) == 1
    assert "(--until)" in capsys.readouterr().err
    assert WAIT(wait_args(until="+1h", contains=["a=1"])) == 1
    assert "--contains filters" in capsys.readouterr().err
    assert len(sent) == 1


def test_wait_names_the_project_of_the_plan_it_waits_on(agent, monkeypatch, capsys):
    sent = hub_answering(monkeypatch, {"id": 45, "wake_at": "2026-10-30T09:00:00+00:00"})
    on = {"on": "plan.step", "contains": ["plan=northwind-site", "step=8", "status=done"], "until": "+12h"}
    assert WAIT(wait_args(**on, project="northwind-studio")) == 0
    ((_, _, body),) = sent
    assert body["project"] == "northwind-studio"
    assert body["contains"] == {"plan": "northwind-site", "step": 8, "status": "done"}
    assert "or sooner on an event plan.step of project northwind-studio" in capsys.readouterr().out
    assert WAIT(wait_args(until="+1h", on="canvas.baseline", project="northwind-studio")) == 1
    assert "--project names the project of a plan" in capsys.readouterr().err
    assert len(sent) == 1


def ask_args(**given):
    base = {
        "category": "scope",
        "question": "Approved W44?",
        "option": ["yes=Approved", "later=Not yet"],
        "context_file": None,
        "recommended": None,
        "recommended_reason": None,
        "reversible": None,
        "undo": None,
        "evidence": None,
        "step": None,
        "attach": None,
        "wait_option": None,
        "owner_only": None,
    }
    return types.SimpleNamespace(**{**base, **given})


def test_ask_marks_the_options_that_wait(agent, monkeypatch, capsys):
    sent = hub_answering(monkeypatch, {"id": 42})
    monkeypatch.setattr(output_files, "attached", lambda home, run_id, files: {})
    assert ASK(ask_args(wait_option=["later"])) == 0
    ((_, _, body),) = sent
    assert body["options"] == [{"key": "yes", "label": "Approved"}, {"key": "later", "label": "Not yet", "waits": True}]
    assert ASK(ask_args(wait_option=["maybe"])) == 1
    assert "names one of the options" in capsys.readouterr().err
    assert ASK(ask_args(wait_option=["yes", "later"])) == 1
    assert "names every one" in capsys.readouterr().err
    assert len(sent) == 1


def test_ask_sends_the_recommended_reason_reversible_undo_and_evidence(agent, monkeypatch, capsys):
    sent = hub_answering(monkeypatch, {"id": 43})
    monkeypatch.setattr(output_files, "attached", lambda home, run_id, files: {})
    given = ask_args(
        recommended="yes",
        recommended_reason="The baseline W44 was approved on the canvas.",
        undo="Reopen the baseline.",
        evidence=["run:12", " P-3/E-2 ", "code:fleet:./api/db.py:9"],
    )
    assert ASK(given) == 0
    ((_, _, body),) = sent
    assert {key: body[key] for key in ("recommended", "recommended_reason", "reversible", "undo", "evidence")} == {
        "recommended": "yes",
        "recommended_reason": "The baseline W44 was approved on the canvas.",
        "reversible": True,
        "undo": "Reopen the baseline.",
        "evidence": ["run:12", "P-3/E-2", "code:fleet:api/db.py:9"],
    }
    assert "warning" not in capsys.readouterr().err
    assert ASK(ask_args(recommended="later", reversible="no")) == 0
    assert sent[-1][2]["reversible"] is False and "undo" not in sent[-1][2] and "evidence" not in sent[-1][2]
    for refused, why in (
        (ask_args(recommended_reason="Because."), "name it with --recommended"),
        (ask_args(recommended="yes", recommended_reason="x" * 501), "1 to 500 characters"),
        (ask_args(reversible="no", undo="Reopen it."), "goes with --reversible yes"),
        (ask_args(evidence=["somewhere"]), "--evidence: evidence is run:ID"),
        (ask_args(evidence=[f"run:{n}" for n in range(1, 22)]), "at most 20 refs"),
    ):
        assert ASK(refused) == 1
        assert why in capsys.readouterr().err
    assert len(sent) == 2


def test_ask_without_recommended_warns_on_stderr_and_still_asks(agent, monkeypatch, capsys):
    sent = hub_answering(monkeypatch, {"id": 44})
    monkeypatch.setattr(output_files, "attached", lambda home, run_id, files: {})
    assert ASK(ask_args()) == 0
    printed = capsys.readouterr()
    assert printed.err.startswith("warning: no --recommended") and "--recommended-reason TEXT" in printed.err
    assert "Decision #44 is open" in printed.out
    assert len(sent) == 1 and "recommended" not in sent[0][2]
