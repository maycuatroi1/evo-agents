from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy")

from evo_agents.hub.kg.build import build as kg_build
from evo_agents.hub.kg.serve import graph as kg_graph
from evo_agents.hub.kg.store import settings as kg_settings
from evo_agents.kg import settings as kg
from evo_agents.kg.rank import semantic


def run(coro):
    return asyncio.run(coro)


class Result:
    def __init__(self, value=None, rows=()):
        self.value, self.rows = value, list(rows)

    def scalar(self):
        return self.value

    def scalar_one(self):
        return self.value

    def __iter__(self):
        return iter(self.rows)


def stub(monkeypatch, overrides=None, mode="index", model=semantic.DEFAULT_MODEL, held=None):
    state = SimpleNamespace(
        overrides=dict(overrides or {}), mode=mode, model=model, changes=list(held or []), writes=[]
    )

    class Conn:
        async def execute(self, statement):
            kind = statement.__visit_name__
            table = statement.table.name if kind == "insert" else None
            if kind == "select" and statement.get_final_froms()[0].name == "kg_settings":
                return Result(state.overrides)
            if table == "kg_settings_changes":
                params = statement.compile().params
                state.changes.insert(
                    0,
                    kg_settings.Change(
                        len(state.changes) + 1,
                        params["kind"],
                        params["changed_by"],
                        params["run_id"],
                        params["reason"],
                        params["figures"],
                        params["before"],
                        params["after"],
                        params["undoes"],
                        None,
                    ),
                )
                return Result(len(state.changes))
            if table == "kg_settings":
                state.overrides = dict(statement.compile().params["overrides"])
                return Result()
            raise AssertionError(str(statement))

    async def read_semantic(conn, project_id):
        return semantic.Settings(state.mode, state.model)

    async def write_semantic(conn, project_id, settings, user_id=None):
        state.mode, state.model = settings.mode, settings.model

    async def changes(conn, project_id, limit=20):
        return state.changes[:limit]

    monkeypatch.setattr(kg_settings.kg_semantic, "read", read_semantic)
    monkeypatch.setattr(kg_settings.kg_semantic, "write", write_semantic)
    monkeypatch.setattr(kg_settings, "changes", changes)
    return state, Conn()


def test_a_project_without_a_row_is_tuned_by_the_defaults_and_its_semantic_row(monkeypatch):
    state, conn = stub(monkeypatch, mode="off")
    assert run(kg_settings.read(conn, 1)) == kg.of({"semantic_mode": "off"})
    state.overrides = {"semantic_weight": 1.5}
    tuned = run(kg_settings.read(conn, 1))
    assert tuned.semantic_weight == 1.5 and tuned.semantic_mode == "off"


def test_a_row_with_a_key_of_a_later_version_keeps_the_known_keys(monkeypatch):
    _, conn = stub(monkeypatch, overrides={"semantic_weight": 2.0, "from_the_future": 1})
    assert run(kg_settings.read(conn, 1)).semantic_weight == 2.0


def test_a_change_keeps_the_override_the_semantic_row_and_who_why_and_the_figures(monkeypatch):
    state, conn = stub(monkeypatch)
    before, after, made = run(
        kg_settings.change(
            conn,
            1,
            {"semantic_weight": 1.0, "semantic_mode": "on"},
            user_id=7,
            run_id=9,
            reason="holdout",
            figures={"mrr": 0.4},
        )
    )
    assert state.overrides == {"semantic_weight": 1.0} and state.mode == "on"
    first = state.changes[0]
    assert (first.changed_by, first.run_id, first.reason, first.figures, first.kind) == (
        7,
        9,
        "holdout",
        {"mrr": 0.4},
        "set",
    )
    assert first.before["semantic_weight"] == kg.DEFAULT.semantic_weight and first.after["semantic_weight"] == 1.0
    assert made == 1 and before.semantic_mode == "index" and after.semantic_mode == "on"


def test_an_unknown_key_or_a_value_out_of_range_writes_nothing(monkeypatch):
    state, conn = stub(monkeypatch)
    for updates in ({"nope": 1}, {"semantic_weight": 1000}):
        with pytest.raises(kg.SettingsError):
            run(kg_settings.change(conn, 1, updates, user_id=7))
    assert state.changes == [] and state.overrides == {}


def test_an_undo_puts_back_the_newest_change_not_undone_and_is_a_change_of_its_own(monkeypatch):
    state, conn = stub(monkeypatch)
    run(kg_settings.change(conn, 1, {"semantic_weight": 1.0}, user_id=7))
    run(kg_settings.change(conn, 1, {"semantic_weight": 2.0}, user_id=7))
    _, after, _ = run(kg_settings.undo(conn, 1, user_id=8))
    assert after.semantic_weight == 1.0 and state.overrides == {"semantic_weight": 1.0}
    assert (state.changes[0].kind, state.changes[0].undoes) == ("undo", 2)
    _, after, _ = run(kg_settings.undo(conn, 1, user_id=8))
    assert after.semantic_weight == kg.DEFAULT.semantic_weight and state.overrides == {}
    with pytest.raises(kg_settings.NothingToUndo):
        run(kg_settings.undo(conn, 1, user_id=8))


def test_a_build_reads_the_overrides_from_a_settings_file_and_none_leaves_no_file(tmp_path):
    kg_build.put_tuning(tmp_path, kg.of({"passage_from": 3000, "semantic_mode": "on"}))
    assert json.loads((tmp_path / kg.SETTINGS_FILE).read_text()) == {"passage_from": 3000}
    kg_build.put_tuning(tmp_path, kg.DEFAULT)
    assert not (tmp_path / kg.SETTINGS_FILE).exists()


def test_a_query_is_answered_with_the_tuning_of_the_project(monkeypatch):
    seen = {}

    class Opened:
        tuning = kg.DEFAULT

    class Handles:
        def call(self, session, owner, tool, arguments):
            seen["tuning"] = session.opened.tuning
            return {}

    monkeypatch.setattr(kg_graph, "HubSession", lambda *a, **k: SimpleNamespace(opened=a[4], explorer=None))
    tuned = kg.of({"semantic_weight": 1.5})
    snapshot = (Opened(), "graph")
    kg_graph.ReadScope("p", None, None, "hub", [None], snapshot).answer(
        Handles(), (1, "p"), "kg_search", {}, tuning=tuned
    )
    assert seen["tuning"] == tuned


def test_a_measure_asks_with_the_current_and_the_candidate_tuning_and_leaves_build_keys_out(monkeypatch):
    from evo_agents.hub.server.kg.routes import settings as route

    used = []

    class Opened:
        tuning = kg.DEFAULT

        def vector_info(self):
            return object()

        def close(self):
            pass

    class Questions:
        def part(self, split):
            return [SimpleNamespace(project=None, id=i) for i in range(3)]

    def score(questions, skipped, available, session, **kw):
        used.append((session.opened.tuning.semantic_weight, session.semantic, len(questions)))
        return {"methods": {"kg_search": {"n": len(questions), "hit@5": 0.5}}}

    monkeypatch.setattr(route, "HubSession", lambda *a, **k: SimpleNamespace(opened=a[4], semantic=False))
    monkeypatch.setattr(route.kg_health_eval, "score", score)
    monkeypatch.setattr(route.kg_health_eval, "GraphCommits", lambda opened: None)
    monkeypatch.setattr(route.kg_health_eval, "drop_stale", lambda qs, commits, project: (qs, []))
    access = SimpleNamespace(rules=SimpleNamespace(ceiling=lambda *a: None, policy=None), max_level=None)
    current = kg.of({"semantic_mode": "index"})
    candidate = kg.of({"semantic_weight": 1.5, "semantic_mode": "on"}, current)
    snapshot = (Opened(), SimpleNamespace(build_id=3))
    found = route._measure(
        "p", access, "cli", frozenset(), [None], (Questions(), "d"), current, candidate, "tune", 2, snapshot
    )
    assert used == [(kg.DEFAULT.semantic_weight, False, 2), (1.5, True, 2)]
    assert found["build_id"] == 3 and found["questions"] == 2 and found["candidate"]["n"] == 2


def _measure_with(monkeypatch, by_type, questions=None):
    from evo_agents.hub.server.kg.routes import settings as route

    class Opened:
        tuning = kg.DEFAULT

        def vector_info(self):
            return None

    def score(qs, skipped, available, session, **kw):
        hit = 0.9 if session.opened.tuning.semantic_weight == kg.DEFAULT.semantic_weight else 0.4
        row = lambda n: {"kg_search": {"n": n, "hit@5": hit, "tokens_per_file": 10.0}}  # noqa: E731
        types = {t: row(n) for t, n in by_type.items()}
        return {"methods": row(sum(by_type.values())), "by_type": types}

    monkeypatch.setattr(route, "HubSession", lambda *a, **k: SimpleNamespace(opened=a[4], semantic=False))
    monkeypatch.setattr(route.kg_health_eval, "score", score)
    monkeypatch.setattr(route.kg_health_eval, "GraphCommits", lambda opened: None)
    monkeypatch.setattr(route.kg_health_eval, "drop_stale", lambda qs, commits, project: (qs, []))
    access = SimpleNamespace(rules=SimpleNamespace(ceiling=lambda *a: None, policy=None), max_level=None)
    current = kg.of({})
    candidate = kg.of({"semantic_weight": 1.5}, current)
    items = (
        [SimpleNamespace(project=None, id="secret-id", question="secret question")] if questions is None else questions
    )

    class Questions:
        def part(self, split):
            return items

    return route._measure(
        "p", access, "cli", frozenset(), [None], (Questions(), "d"), current, candidate, "tune", 5,
        (Opened(), SimpleNamespace(build_id=3)),
    )  # fmt: skip


def test_a_measure_over_two_question_types_returns_n_and_hit_of_each_for_both_settings(monkeypatch):
    found = _measure_with(monkeypatch, {"lookup": 4, "trace": 2})
    assert set(found["by_type"]) == {"lookup", "trace"}
    assert found["by_type"]["lookup"]["current"]["n"] == 4 and found["by_type"]["lookup"]["current"]["hit@5"] == 90.0
    assert found["by_type"]["trace"]["candidate"]["n"] == 2 and found["by_type"]["trace"]["candidate"]["hit@5"] == 40.0
    assert found["by_type"]["trace"]["current"]["tokens_per_file"] == 10.0


def test_a_measure_without_an_eval_set_or_a_question_has_no_by_type_and_says_why(monkeypatch):
    from evo_agents.hub.server.kg.routes import settings as route

    access = SimpleNamespace(rules=SimpleNamespace(ceiling=lambda *a: None, policy=None), max_level=None)
    none = route._measure("p", access, "cli", frozenset(), [None], None, kg.DEFAULT, kg.DEFAULT, "tune", 5)
    assert none == {"why": "the project has no eval set yet"}
    empty = _measure_with(monkeypatch, {"lookup": 1}, questions=[])
    assert "no tune question" in empty["why"] and "by_type" not in empty
    out = route.MeasureOut(
        build_id=None, split="tune", questions=0, current=None, candidate=None, candidate_settings={}, needs_rebuild=[]
    )
    assert out.by_type is None


def test_a_measure_response_holds_no_question_id_or_answer(monkeypatch):
    found = _measure_with(monkeypatch, {"lookup": 4, "trace": 2})
    text = json.dumps(found)
    assert "secret" not in text and "question" not in text.replace('"questions"', "")


def test_a_measure_waits_the_measure_timeout_not_the_hub_default(monkeypatch, capsys):
    from evo_agents.hub.cli import base
    from evo_agents.hub.cli import kg as kg_cli
    from evo_agents.hub.cli.kg import settings as kg_settings_cli

    calls = []

    class FakeHub:
        def call(self, method, path, body=None, *, timeout=None):
            calls.append((method, path, timeout))
            return {"build_id": 3, "split": "tune", "questions": 5, "current": {}, "candidate": {}}

    monkeypatch.setattr(base, "signed_in", lambda: (FakeHub(), None))
    args = SimpleNamespace(project="evo-agents", settings=None, split="tune", max_questions=5, json=True)
    assert kg_settings_cli.MEASURE(args) == 0
    assert calls == [("POST", "/v1/kg/evo-agents/measure", kg_cli.MEASURE_TIMEOUT)]
    assert kg_cli.MEASURE_TIMEOUT >= 600
    assert json.loads(capsys.readouterr().out)["build_id"] == 3


def _measure_cli(monkeypatch, capsys, by_type, as_json, values=None, mode="index", tmp_path=None):
    from evo_agents.hub.cli import base
    from evo_agents.hub.cli.kg import settings as kg_settings_cli

    figures = lambda hit: {"n": 3, "hit@5": hit}  # noqa: E731
    found = {
        "build_id": 3, "split": "tune", "questions": 6, "current": {}, "candidate": {},
        "by_type": {t: {"current": figures(c), "candidate": figures(d)} for t, (c, d) in by_type.items()},
        "candidate_settings": {"semantic_mode": mode},
    }  # fmt: skip
    path = None
    if values is not None:
        path = tmp_path / "candidate.json"
        path.write_text(json.dumps(values))

    class FakeHub:
        def call(self, *a, **k):
            return found

    monkeypatch.setattr(base, "signed_in", lambda: (FakeHub(), None))
    args = SimpleNamespace(project="p", settings=path, split="tune", max_questions=5, json=as_json)
    assert kg_settings_cli.MEASURE(args) == 0
    return capsys.readouterr().out


def test_a_measure_json_holds_by_type(monkeypatch, capsys):
    out = _measure_cli(monkeypatch, capsys, {"lookup": (90.0, 40.0)}, True)
    assert json.loads(out)["by_type"]["lookup"]["candidate"]["hit@5"] == 40.0


def test_a_measure_text_names_each_type_whose_hit_falls_and_not_one_that_holds(monkeypatch, capsys):
    out = _measure_cli(monkeypatch, capsys, {"lookup": (90.0, 40.0), "trace": (50.0, 60.0)}, False)
    lines = {line.split(":")[0].strip(): line for line in out.splitlines() if line.startswith("  ")}
    assert "LOWER" in lines["lookup"] and "LOWER" not in lines["trace"]


def test_a_measure_of_semantic_weight_in_index_mode_carries_a_note(monkeypatch, capsys, tmp_path):
    out = _measure_cli(monkeypatch, capsys, {}, True, {"semantic_weight": 0.7}, "index", tmp_path)
    assert "semantic_weight" in json.loads(out)["notes"][0]
    text = _measure_cli(monkeypatch, capsys, {}, False, {"semantic_weight": 0.7}, "off", tmp_path)
    assert "note: semantic_weight" in text


def test_a_measure_with_semantic_mode_on_or_no_weight_carries_no_note(monkeypatch, capsys, tmp_path):
    on = {"semantic_mode": "on", "semantic_weight": 0.7}
    out = _measure_cli(monkeypatch, capsys, {}, True, on, "on", tmp_path)
    assert json.loads(out)["notes"] == []
    out = _measure_cli(monkeypatch, capsys, {}, True, {"bm25_name": 2.0}, "index", tmp_path)
    assert json.loads(out)["notes"] == []


def test_a_hub_build_reads_the_ontology_of_the_strategy_its_settings_name():
    own = {"node_kinds": ["Concept", "Work"], "relations": ["related_to"]}
    config = {"knowledge": {"version": 1, "ontology": "ontology.yaml"}, "ontology": own}
    knowledge, ontology = kg_build.knowledge_and_ontology(
        config, [], kg.of({"strategy": "entity-graph-api"}, kg.DEFAULT)
    )
    assert knowledge["ontology"] == "ontology.yaml"
    assert ontology["node_kinds"][:2] == ["Concept", "Work"] and "Artifact" in ontology["node_kinds"]
    assert ontology["relations"] == ["related_to", "relates_to"]
    assert own == {"node_kinds": ["Concept", "Work"], "relations": ["related_to"]}, "the config itself is not changed"

    bare = {"knowledge": {"version": 1}, "ontology": None}
    knowledge, ontology = kg_build.knowledge_and_ontology(bare, [], kg.of({"strategy": "entity-graph-api"}, kg.DEFAULT))
    assert knowledge["ontology"] == "ontology.yaml" and "relates_to" in ontology["relations"]

    for tuning in (None, kg.DEFAULT, kg.of({"strategy": "code"}, kg.DEFAULT), kg.of({"strategy": "gone"}, kg.DEFAULT)):
        assert kg_build.knowledge_and_ontology(bare, [], tuning) == ({"version": 1}, None)


def test_a_tune_measure_sets_aside_the_questions_whose_answers_left_the_graph_and_a_holdout_measure_does_not(
    monkeypatch,
):
    from evo_agents.hub.server.kg.routes import settings as route

    stale = SimpleNamespace(project=None, id="gone")
    live = SimpleNamespace(project=None, id="live")
    asked = []

    def score(qs, skipped, available, session, **kw):
        asked.append([q.id for q in qs])
        return {"methods": {"kg_search": {"n": len(qs), "hit@5": 1.0}}}

    class Opened:
        tuning = kg.DEFAULT

        def vector_info(self):
            return None

    class Questions:
        def part(self, split):
            return [stale, live]

    monkeypatch.setattr(route, "HubSession", lambda *a, **k: SimpleNamespace(opened=a[4], semantic=False))
    monkeypatch.setattr(route.kg_health_eval, "score", score)
    monkeypatch.setattr(route.kg_health_eval, "GraphCommits", lambda opened: None)
    monkeypatch.setattr(
        route.kg_health_eval, "drop_stale", lambda qs, commits, project: ([q for q in qs if q is live], [stale])
    )
    access = SimpleNamespace(rules=SimpleNamespace(ceiling=lambda *a: None, policy=None), max_level=None)
    snapshot = (Opened(), SimpleNamespace(build_id=3))

    def measure(split):
        args = ("p", access, "cli", frozenset(), [None], (Questions(), "d"), kg.DEFAULT, kg.DEFAULT, split, 5, snapshot)
        return route._measure(*args)

    tune = measure("tune")
    assert asked == [["live"], ["live"]] and tune["questions"] == 1 and tune["skipped_stale"] == 1
    asked.clear()
    holdout = measure("holdout")
    assert asked == [["gone", "live"], ["gone", "live"]] and holdout["questions"] == 2 and holdout["skipped_stale"] == 0


def _measured(monkeypatch, part, live_ids, split):
    from evo_agents.hub.server.kg.routes import settings as route

    questions = [SimpleNamespace(project=None, id=name) for name in part]

    class Opened:
        tuning = kg.DEFAULT

        def vector_info(self):
            return None

    def drop_stale(qs, commits, project):
        return [q for q in qs if q.id in live_ids], [q for q in qs if q.id not in live_ids]

    async def measuring(engine, user, project, values):
        return SimpleNamespace(
            access=SimpleNamespace(
                project_id=1, rules=SimpleNamespace(ceiling=lambda *a: None, policy=None), max_level=None
            ),
            graphs=[None],
            audience=frozenset(),
            found_set=(SimpleNamespace(part=lambda s: questions), "d"),
            current=kg.DEFAULT,
            candidate=kg.DEFAULT,
            needs_rebuild=[],
        )

    async def snapshot_view(*a):
        return Opened(), SimpleNamespace(build_id=3)

    def score(qs, skipped, available, session, **kw):
        return {"methods": {"kg_search": {"n": len(qs), "hit@5": 1.0}}}

    monkeypatch.setattr(route.service, "measuring", measuring)
    monkeypatch.setattr(route, "snapshot_view", snapshot_view)
    monkeypatch.setattr(route, "read_sink", lambda access, kind: "cli")
    monkeypatch.setattr(route, "HubSession", lambda *a, **k: SimpleNamespace(opened=a[4], semantic=False))
    monkeypatch.setattr(route.kg_health_eval, "score", score)
    monkeypatch.setattr(route.kg_health_eval, "GraphCommits", lambda opened: None)
    monkeypatch.setattr(route.kg_health_eval, "drop_stale", drop_stale)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=None)))
    body = route.MeasureBody(split=split, values={})
    return asyncio.run(route.measure(request, "p", body, None)).model_dump()


def test_a_tune_measure_whose_questions_all_left_the_graph_reports_how_many_it_set_aside(monkeypatch):
    out = _measured(monkeypatch, ["a", "b", "c"], set(), "tune")
    assert out["questions"] == 0 and out["skipped_stale"] == 3
    assert out["why"] == "every tune question names only files absent from the graph"


def test_a_mixed_tune_measure_reports_the_live_and_the_stale_questions_and_holdout_keeps_them_all(monkeypatch):
    tune = _measured(monkeypatch, ["a", "b", "c"], {"b"}, "tune")
    assert tune["questions"] == 1 and tune["skipped_stale"] == 2 and tune["why"] is None
    holdout = _measured(monkeypatch, ["a", "b", "c"], {"b"}, "holdout")
    assert holdout["questions"] == 3 and holdout["skipped_stale"] == 0 and holdout["why"] is None
