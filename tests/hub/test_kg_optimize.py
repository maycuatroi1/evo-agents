from datetime import datetime, timedelta
from functools import partial
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy", reason="the hub tables need the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub.kg.runs import optimize as model
from evo_agents.hub.server.kg.service import optimize as optimize_service
from tests.hub import pg


def found(hit: float, n: int = 400, tph: float = 100.0, tpf: float = 50.0, p95: float = 200.0) -> dict:
    return {"n": n, "hit@5": hit, "tokens_per_hit": tph, "tokens_per_file": tpf, "p95_ms": p95}


def test_figures_take_hit_at_five_in_percent_and_leave_out_an_empty_row():
    row = {"n": 20, "hit@5": 0.55, "tokens_per_hit": 812.5, "tokens_per_file": 400.0, "p95_ms": 31.0, "mrr": 0.4}
    assert model.figures(row) == {"n": 20, "hit@5": 55.0, "tokens_per_hit": 812.5, "tokens_per_file": 400.0,
                                  "p95_ms": 31.0}  # fmt: skip
    assert model.figures({"n": 0}) is None and model.figures(None) is None


def test_figures_and_text_carry_the_slow_count_only_when_it_was_recorded():
    row = {"n": 20, "hit@5": 0.5, "tokens_per_hit": 1.0, "tokens_per_file": 2.0, "p95_ms": 31.0}
    assert "slow" not in model.figures(row)
    assert "slow" not in model.figures({**row, "slow": 3}) and "slow" not in model.figures({**row, "slow_ms": 1000.0})
    kept = model.figures({**row, "slow": 0, "slow_ms": 1000.0})
    assert (kept["slow"], kept["slow_ms"]) == (0, 1000.0)
    assert "0/20 at >= 1000 ms" in model._figure_text(kept)
    assert "at >=" not in model._figure_text(model.figures(row))


def test_the_noise_comes_from_the_questions_asked_with_a_floor():
    assert model.hit_noise(found(50.0, n=100)) == 10.0
    assert model.hit_noise(found(99.9, n=100000)) == model.NOISE_FLOOR_POINTS
    assert model.token_noise(found(60.0, n=400)) == pytest.approx(0.0816, abs=1e-4)
    assert model.token_noise(found(99.0, n=100000)) == model.TOKEN_NOISE_FLOOR


def test_a_regression_is_a_move_beyond_the_noise_of_before():
    before = found(60.0)
    assert model.regressions(before, found(57.0)) == []
    assert model.regressions(before, found(60.0, tph=105.0)) == []
    worse = model.regressions(before, found(54.0, tph=109.0))
    assert len(worse) == 2 and worse[0].startswith("hit@5 fell from 60% to 54%")
    assert "tokens per hit" in worse[1]
    assert model.regressions(None, found(10.0)) == [] and model.regressions(before, None) == []


def test_the_semantic_gate_is_criterion_a12():
    words = found(50.0)
    on = model.semantic_gate(words, found(56.0, p95=300.0), "index")
    assert (on["decision"], on["mode"], on["gain"]) == (model.ON, "on", 6.0)
    short = model.semantic_gate(words, found(53.0), "on")
    assert (short["decision"], short["mode"]) == (model.OFF, "index")
    assert "+3 points" in short["reason"]
    assert model.semantic_gate(words, found(53.0), "off")["decision"] == model.KEEP
    costly = model.semantic_gate(words, found(60.0, tpf=60.0), "index")
    assert costly["decision"] == model.KEEP and "tokens per answer file" in costly["reason"]
    slow = model.semantic_gate(words, found(60.0, p95=1000.0), "on")
    assert slow["mode"] == "index" and "p95" in slow["reason"]
    none = model.semantic_gate(words, None, "off", "the graph holds no vectors")
    assert (none["decision"], none["mode"], none["reason"]) == (model.UNAVAILABLE, "off", "the graph holds no vectors")


def test_the_weight_moves_only_beyond_the_noise_with_enough_questions_and_labels():
    tuned = {"0": found(40.0), "0.5": found(48.0), "1": found(50.0), "2": found(60.0)}
    moved = model.best_weight(tuned, 1.0, 25)
    assert (moved["weight"], moved["changed"]) == (2.0, True)
    assert moved["tried"] == {"0": 40.0, "0.5": 48.0, "1": 50.0, "2": 60.0}
    assert model.best_weight(tuned, 1.0, 5)["changed"] is False
    few = {key: {**value, "n": 10} for key, value in tuned.items()}
    assert model.best_weight(few, 1.0, 25)["changed"] is False
    close = {"1": found(50.0), "2": found(53.0)}
    assert model.best_weight(close, 1.0, 25) == {**model.best_weight(close, 1.0, 25), "weight": 1.0, "changed": False}


def test_the_older_graph_note_names_the_measured_build_and_the_newest_one_without_denying_a_success():
    newest = SimpleNamespace(id=74199, status="queued")
    note = optimize_service._older_graph_note(74082, newest)
    assert (
        note
        == "measured the graph of build #74082: build #74199, the newest with queued_at at or after the checkpoint, was queued"
    )
    assert "failed" in optimize_service._older_graph_note(7, SimpleNamespace(id=9, status="failed"))
    assert (
        optimize_service._older_graph_note(7, None)
        == "measured the graph of build #7: no build with queued_at at or after the checkpoint was found"
    )
    assert optimize_service._older_graph_note(None, None).startswith("measured the latest graph:")


def test_no_note_claims_a_request_a_creation_or_a_reuse_the_query_did_not_prove():
    notes = [
        optimize_service._older_graph_note(7, None),
        optimize_service._older_graph_note(7, None, 2),
        *(
            optimize_service._older_graph_note(7, SimpleNamespace(id=9, status=status), 2)
            for status in ("queued", "running", "failed")
        ),
    ]
    for note in notes:
        assert "no build was requested" not in note and "no build request" not in note
        assert "created" not in note and "reused" not in note and "after the review" not in note
    assert notes[1].endswith("the build queue returned build #2 at the checkpoint")


def test_the_report_holds_the_figures_the_decisions_and_the_handover():
    body = {
        "before": {"build_id": 3, "holdout": found(60.0), "review_open": 4, "coverage": {"sources": 2},
                   "sessions": {"click_rate": 0.42, "searches": 50, "new_labels": 21}},
        "after": {"build_id": 5, "holdout": found(50.0), "review_open": 1},
        "semantic": {"decision": "keep", "mode": "off", "reason": "no vectors", "words": found(60.0)},
        "asked": {"weight": 1.0, "reason": "the weight stays"},
        "decisions": {"numbers": [7, 8], "why": "the review queue's fixes"},
        "pulls": [{"repo": "evo-agents", "pr_url": "https://github.com/o/r/pull/9", "state": "merged"}],
        "regressions": ["hit@5 fell from 60% to 50%, beyond the noise of 4.9 points"],
    }  # fmt: skip
    text = model.report_text("demo", 4, body, "done")
    assert text.startswith(
        "**KG optimize of demo measured, with a regression for the Curator to judge: hit@5 60.0% to 50.0%** (KG optimize"
    )
    for piece in ("click_rate 0.42", "21 new labels", "Search by meaning: keep", "#7, #8", "pull/9: merged",
                  "Nothing was undone", "next kg_init run", "Open review items: 4 before, 1 after", "Jev: off"):  # fmt: skip
        assert piece in text, piece
    assert "·" not in text
    assert model.summary("demo", {}, "running") == "KG optimize of demo in flight (running)"
    lines = model.prompt_lines(4, body)
    assert lines[1] == "# KG optimize run #4" and any("kg_health" in line for line in lines)


if pg.DSN:
    from sqlalchemy import func, insert, select, update

    from evo_agents.hub.kg.build import asked as kg_asked
    from evo_agents.hub.server import brief
    from evo_agents.hub.server.collect import collect, review_prompt
    from evo_agents.hub.server.kg.routes import optimize as kg_optimize
    from evo_agents.hub.server.kg.service import health as kg_health
    from evo_agents.hub.server.kg.service import passes as kg_passes
    from evo_agents.hub.server.kg.service import review as kg_review
    from evo_agents.hub.tables import core as tables
    from tests.hub.live import sql
    from tests.hub.test_curator import NIGHT, OWNER, PROJECT, count, night, set_run, user_id  # noqa: F401
    from tests.hub.test_review_runs import collected, review  # noqa: F401 (review is a fixture)
    from tests.hub.test_runs import web_client  # noqa: F401 (a fixture)

needs_pg = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)
KNOWLEDGE = {"project": PROJECT if pg.DSN else "x", "sources": []}
OPTIMIZE = f"/v1/kg/{PROJECT if pg.DSN else 'x'}/optimize"


def project_id(db) -> int:
    return sql(db, select(tables.projects.c.id).where(tables.projects.c.name == PROJECT))[0][0]


def configured(world) -> int:
    db, pid = world.db, project_id(world.db)
    values = {"project_id": pid, "digest": "sha256:" + "0" * 64, "knowledge": KNOWLEDGE}
    sql(db, insert(tables.kg_configs).values(**values, updated_by=user_id(db, OWNER)))
    return built(db, pid)


def succeeded() -> dict:
    values = {
        "status": "succeeded",
        "content_hash": "sha256:" + "c" * 64,
        "nodes": 9,
        "edges": 9,
        "started_at": func.now(),
    }
    return values | {
        "finished_at": func.now(),
        "artifact_sha256": "e" * 64,
        "artifact_size": 10,
        "coverage": {"sources": 1},
    }


def built(db, pid: int) -> int:
    b = tables.kg_builds
    return sql(db, insert(b).values(project_id=pid, **succeeded()).returning(b.c.id))[0][0]


def optimize_row(db, run_id: int) -> dict:
    o = tables.kg_optimize_runs
    (row,) = sql(db, select(o).where(o.c.id == run_id))
    return dict(zip(o.c.keys(), row, strict=True))


class Measures:
    def __init__(self, db, *hits: float):
        self.db, self.hits, self.calls = db, list(hits), []

    async def __call__(self, engine, ctx, blobs, data_dir, weight, tune):
        self.calls.append((weight, tune))
        b = tables.kg_builds
        async with engine.begin() as conn:
            build_id = await conn.scalar(
                select(func.max(b.c.id)).where(b.c.project_id == ctx.project_id, b.c.status == "succeeded")
            )
        row = {"n": 400, "hit@5": self.hits.pop(0) / 100, "tokens_per_hit": 100.0, "tokens_per_file": 50.0,
               "p95_ms": 20.0}  # fmt: skip
        figures = model.figures(row)
        return {"build_id": build_id, "words": figures, "meaning": None, "why_meaning": "the graph holds no vectors",
                "tuned": {}, "review": {"build_id": build_id, "open": {"dangling_mention": 3}}}  # fmt: skip


def advanced(world, measure, now=None) -> dict:
    state = world.client.app.state
    advance = partial(
        kg_passes.advance_optimize, state.engine, measure=measure, now=now, data_dir=state.config.data_dir
    )
    return world.client.portal.call(advance)


def applying(monkeypatch, numbers: list[int]) -> list:
    calls = []

    async def apply_review(engine, read, decide, user, project, body):
        calls.append((project, body.origin, body.run_id, user.login))
        decisions = [SimpleNamespace(number=n) for n in numbers]
        return SimpleNamespace(rev=len(numbers), left=0, items=[SimpleNamespace(decisions=decisions)])

    monkeypatch.setattr(kg_review, "apply", apply_review)
    return calls


@needs_pg
def test_a_writer_starts_a_run_and_a_second_call_returns_the_one_in_flight(review):
    client, db, headers = review.client, review.db, review.headers
    refused = client.post(OPTIMIZE, headers=headers["owner"])
    assert refused.status_code == 409 and "no knowledge config" in refused.json()["message"]
    configured(review)
    assert client.post(OPTIMIZE, headers=headers["reader"]).status_code == 403
    first = client.post(OPTIMIZE, headers=headers["owner"])
    assert first.status_code == 201, first.text
    run = first.json()
    assert (run["via"], run["state"], run["project"]) == ("manual", "measuring", PROJECT)
    again = client.post(OPTIMIZE, headers=headers["other"])
    assert again.status_code == 200 and again.json()["id"] == run["id"]
    listed = client.get(OPTIMIZE, headers=headers["reader"]).json()
    assert listed["active"]["id"] == run["id"] and [item["id"] for item in listed["runs"]] == [run["id"]]
    assert count(db, tables.kg_optimize_runs) == 1


@needs_pg
def test_without_a_night_shift_nothing_starts(review):
    configured(review)
    sql(review.db, tables.schedules.delete())
    refused = review.client.post(OPTIMIZE, headers=review.headers["owner"])
    assert refused.status_code == 409 and "no night shift" in refused.json()["message"]


@needs_pg
def test_an_asked_for_run_measures_reviews_applies_measures_again_and_reports(review, monkeypatch):
    client, db, owner = review.client, review.db, review.headers["owner"]
    before = configured(review)
    run_id = client.post(OPTIMIZE, headers=owner).json()["id"]
    measure = Measures(db, 60.0, 61.0)
    assert advanced(review, measure) == {"measured": 1}
    row = optimize_row(db, run_id)
    assert row["state"] == "running" and row["before_build_id"] == before and row["agent_run_id"] is not None
    assert measure.calls == [(1.0, True)]
    body = row["body"]
    assert body["before"]["holdout"]["hit@5"] == 60.0 and body["before"]["review_open"] == 3
    assert body["before"]["coverage"] == {"sources": 1} and body["before"]["sessions"]["searches"] == 0
    assert body["semantic"]["decision"] == model.UNAVAILABLE and body["semantic"]["mode"] == "index"
    r = tables.runs
    agent = row["agent_run_id"]
    ((kind, title, state, budget),) = sql(db, select(r.c.kind, r.c.title, r.c.state, r.c.budget).where(r.c.id == agent))
    assert (kind, title, state) == ("review", f"KG optimize of {PROJECT}", "queued")
    assert budget["max_usd"] <= 0.5
    view = SimpleNamespace(id=agent, project=PROJECT, repos=[])
    prompt = client.portal.call(partial(_prompt, client.app.state.engine, view))
    assert "# KG optimize run #" in prompt and "- kg_health:" in prompt and "- environment:" not in prompt

    outside = NIGHT + timedelta(hours=10)
    collected(client, outside)
    assert sql(db, select(r.c.state).where(r.c.id == agent))[0][0] == "queued"

    assert advanced(review, measure) == {"running": 1}
    set_run(db, agent, state="cancelled", finished_at=func.now())
    calls = applying(monkeypatch, [])
    assert advanced(review, measure) == {"applied": 1}
    assert calls == [(PROJECT, "kg-optimize", agent, OWNER)]
    assert optimize_row(db, run_id)["state"] == "after"
    assert advanced(review, measure) == {"waiting": 1}
    later = sql(db, select(func.now() + timedelta(hours=7)))[0][0]
    assert advanced(review, measure, now=later) == {"done": 1}
    row = optimize_row(db, run_id)
    assert row["state"] == "done" and row["ended_at"] is not None and row["body"]["regressions"] == []
    queued = row["body"]["after_build_queued"]
    assert row["body"]["notes"] == [
        f"measured the graph of build #{before}: build #{queued}, the newest with queued_at at or after the checkpoint, was queued"
    ]
    n = tables.notifications
    ((user, notice, title, text),) = sql(
        db, select(n.c.user_id, n.c.notice_kind, n.c.title, n.c.body).where(n.c.notice_kind == "kg_optimize")
    )
    assert (user, notice) == (user_id(db, OWNER), "kg_optimize")
    assert title == f"KG optimize of {PROJECT} measured: hit@5 60.0% to 61.0%" and text == row["report"]
    assert row["body"]["handover"]["after"]["hit@5"] == 61.0 and row["body"]["handover"]["regressions"] == []
    assert row["notification_id"] is not None and "click_rate" in text

    async def facts(engine):
        async with engine.begin() as conn:
            return await kg_optimize.brief_facts(conn, project_id(db))

    shown = client.portal.call(partial(facts, client.app.state.engine))
    assert (shown["id"], shown["state"]) == (run_id, "done")
    line = brief.compose(PROJECT, {**_brief_facts(), "kg_optimize": shown}, "UTC")[1]
    assert f"KG optimize run #{run_id} (done): KG optimize of {PROJECT} measured" in line
    assert client.post(OPTIMIZE, headers=owner).status_code == 201


def _after_the_review(review, monkeypatch):
    client, db = review.client, review.db
    before = configured(review)
    run_id = client.post(OPTIMIZE, headers=review.headers["owner"]).json()["id"]
    measure = Measures(db, 60.0, 61.0)
    assert advanced(review, measure) == {"measured": 1}
    set_run(db, optimize_row(db, run_id)["agent_run_id"], state="cancelled", finished_at=func.now())
    applying(monkeypatch, [])
    assert advanced(review, measure) == {"applied": 1}
    body = optimize_row(db, run_id)["body"]
    _kept(db, before)
    return run_id, measure, before, body["after_build_queued"], datetime.fromisoformat(body["after_queued_at"])


def _kept(db, build_id: int) -> int:
    heads = tables.kg_graph_heads
    sql(db, heads.delete().where(heads.c.project_id == project_id(db)))
    sql(
        db,
        insert(heads).values(
            project_id=project_id(db), build_id=build_id, content_hash="sha256:" + "c" * 64, top_label=[0, 0]
        ),
    )
    return build_id


def _status(db, build_id: int, status: str) -> None:
    b = tables.kg_builds
    values = succeeded() if status == "succeeded" else {"status": status}
    if status in ("running", "failed"):
        values["started_at"] = func.now()
    if status == "failed":
        values |= {"finished_at": func.now(), "error": "the build broke"}
    sql(db, update(b).where(b.c.id == build_id).values(**values))


@needs_pg
def test_an_older_graph_measured_with_successful_builds_between_waits_six_hours_then_says_so_truly(review, monkeypatch):
    db = review.db
    run_id, measure, _, queued, queued_at = _after_the_review(review, monkeypatch)
    _status(db, queued, "succeeded")
    middle = _kept(db, built(db, project_id(db)))
    b = tables.kg_builds
    newest = sql(db, insert(b).values(project_id=project_id(db), status="queued").returning(b.c.id))[0][0]
    assert advanced(review, measure, now=queued_at + timedelta(minutes=359)) == {"waiting": 1}
    assert optimize_row(db, run_id)["state"] == "after" and len(measure.calls) == 1
    _status(db, newest, "running")
    assert advanced(review, measure, now=queued_at + timedelta(minutes=359)) == {"waiting": 1}
    assert advanced(review, measure, now=queued_at + timedelta(minutes=360)) == {"done": 1}
    row = optimize_row(db, run_id)
    assert row["after_build_id"] == middle and len(measure.calls) == 2
    assert row["body"]["notes"] == [
        f"measured the graph of build #{middle}: build #{newest}, the newest with queued_at at or after the checkpoint, was running"
    ]
    assert row["body"]["after"]["holdout"]["hit@5"] == 61.0


@needs_pg
def test_a_failed_newest_build_or_none_at_all_is_measured_at_once_and_named(review, monkeypatch):
    db = review.db
    run_id, measure, before, queued, queued_at = _after_the_review(review, monkeypatch)
    _status(db, queued, "failed")
    assert advanced(review, measure, now=queued_at + timedelta(minutes=1)) == {"done": 1}
    row = optimize_row(db, run_id)
    assert row["after_build_id"] == before and len(measure.calls) == 2
    assert row["body"]["notes"] == [
        f"measured the graph of build #{before}: build #{queued}, the newest with queued_at at or after the checkpoint, was failed"
    ]


@needs_pg
def test_no_build_requested_after_the_review_is_measured_at_once_and_named(review, monkeypatch):
    db = review.db
    run_id, measure, before, queued, queued_at = _after_the_review(review, monkeypatch)
    b = tables.kg_builds
    sql(db, update(b).where(b.c.id == queued).values(queued_at=queued_at - timedelta(minutes=1)))
    assert advanced(review, measure, now=queued_at + timedelta(minutes=1)) == {"done": 1}
    row = optimize_row(db, run_id)
    assert row["after_build_id"] == before and len(measure.calls) == 2
    assert row["body"]["notes"] == [
        f"measured the graph of build #{before}: no build with queued_at at or after the checkpoint was found;"
        f" the build queue returned build #{queued} at the checkpoint"
    ]


@needs_pg
def test_a_build_queued_exactly_at_the_checkpoint_is_the_newest_one_named(review, monkeypatch):
    db = review.db
    run_id, measure, before, queued, queued_at = _after_the_review(review, monkeypatch)
    b = tables.kg_builds
    sql(db, update(b).where(b.c.id == queued).values(queued_at=queued_at))
    _status(db, queued, "failed")
    assert advanced(review, measure, now=queued_at + timedelta(minutes=1)) == {"done": 1}
    assert optimize_row(db, run_id)["body"]["notes"] == [
        f"measured the graph of build #{before}: build #{queued}, the newest with queued_at at or after the checkpoint,"
        " was failed"
    ]


@needs_pg
def test_a_graph_caught_up_with_the_newest_build_gives_no_note(review, monkeypatch):
    db = review.db
    run_id, measure, _, _, queued_at = _after_the_review(review, monkeypatch)
    caught = _kept(db, built(db, project_id(db)))
    assert advanced(review, measure, now=queued_at + timedelta(minutes=1)) == {"done": 1}
    row = optimize_row(db, run_id)
    assert row["after_build_id"] == caught and row["body"].get("notes", []) == [] and len(measure.calls) == 2


async def _prompt(engine, view) -> str:
    async with engine.begin() as conn:
        return await review_prompt(conn, view)


def _brief_facts() -> dict:
    return {
        "night": "2026-10-08",
        "in_window": False,
        "window": {"start": "22:00", "end": "06:00", "timezone": "UTC"},
        "paused": False,
        "state": "idle",
        "runs": {"total": 0, "done": 0, "failed": 0, "cancelled": 0, "active": 0, "listed": []},
        "cost_usd": 0.0,
        "budget_usd": 2.0,
        "review_run": None,
        "merged": [],
        "awaiting_merge": {"total": 0, "listed": []},
        "planned_changes": {"total": 0, "listed": []},
        "decisions": {"open": 0, "listed": []},
        "proposals": {"open": 0, "in_inbox": 0, "listed": []},
        "pool": {"id": 1, "name": f"agent-{PROJECT}", "nodes": 1, "ready": 1, "why": None},
    }


@needs_pg
def test_a_worse_holdout_is_handed_over_and_nothing_is_undone(review, monkeypatch):
    client, db, owner = review.client, review.db, review.headers["owner"]
    configured(review)
    pid = project_id(db)
    d = tables.kg_decisions
    for number in (1, 2):
        sql(db, insert(d).values(project_id=pid, number=number, kind="deprecate", state="active", src=f"n{number}"))
    run_id = client.post(OPTIMIZE, headers=owner).json()["id"]
    measure = Measures(db, 60.0, 40.0)
    assert advanced(review, measure) == {"measured": 1}
    agent = optimize_row(db, run_id)["agent_run_id"]
    set_run(db, agent, state="cancelled", finished_at=func.now())
    applying(monkeypatch, [1, 2])
    assert advanced(review, measure) == {"applied": 1}
    o = tables.kg_optimize_runs
    sql(db, update(o).where(o.c.id == run_id).values(asked_weight=0.5))
    later = sql(db, select(func.now() + timedelta(hours=7)))[0][0]
    assert advanced(review, measure, now=later) == {"done": 1}
    row = optimize_row(db, run_id)
    assert row["state"] == "done" and row["body"]["regressions"][0].startswith("hit@5 fell from 60% to 40%")
    assert "undone" not in row["body"]
    handed = row["body"]["handover"]
    assert (handed["before"]["hit@5"], handed["after"]["hit@5"]) == (60.0, 40.0)
    assert handed["decisions"] == [1, 2] and handed["semantic"]["mode"] == "index"
    assert sorted(sql(db, select(d.c.number, d.c.state).where(d.c.project_id == pid))) == [(1, "active"), (2, "active")]
    assert "Nothing was undone" in row["report"] and "Regression: hit@5 fell" in row["report"]

    async def weight(engine):
        async with engine.begin() as conn:
            return await kg_asked.asked_weight(conn, pid)

    assert client.portal.call(partial(weight, client.app.state.engine)) == 0.5


@needs_pg
def test_the_night_run_holds_the_review_until_measured_then_adds_the_kg_health_lens(review, monkeypatch, tmp_path):
    client, db = review.client, review.db
    configured(review)

    async def unmeasured(engine, **options):
        return None

    monkeypatch.setattr(kg_health, "measure", unmeasured)
    monkeypatch.setattr(kg_passes, "advance_optimize", unmeasured)
    measuring = client.portal.call(partial(collect, client.app.state.engine, now=NIGHT, data_dir=tmp_path))
    assert measuring == {"collected": 1, "reopened": 0}
    o = tables.kg_optimize_runs
    ((run_id, via, night_of, state),) = sql(db, select(o.c.id, o.c.via, o.c.night, o.c.state))
    assert (via, state, night_of.isoformat()) == ("night", "measuring", "2026-10-08")
    sql(db, update(o).where(o.c.id == run_id).values(state="running"))
    assert collected(client, NIGHT + timedelta(minutes=1)) == {"review": 1, "reopened": 0}
    cf = tables.curator_figures
    ((figures, review_run),) = sql(db, select(cf.c.figures, cf.c.run_id))
    assert "kg_health" in figures["lenses"] and len(figures["lenses"]) in (3, 4)
    assert optimize_row(db, run_id)["agent_run_id"] == review_run
    assert count(db, o) == 1


@needs_pg
def test_a_failing_measure_ends_the_run_failed_with_a_report(review):
    client, db, owner = review.client, review.db, review.headers["owner"]
    configured(review)
    run_id = client.post(OPTIMIZE, headers=owner).json()["id"]

    async def broken(engine, ctx, blobs, data_dir, weight, tune):
        return {"why": "the project's eval set has no holdout question"}

    assert advanced(review, broken) == {"failed": 1}
    row = optimize_row(db, run_id)
    assert row["state"] == "failed" and row["error"] == "the project's eval set has no holdout question"
    assert row["report"].startswith(f"**KG optimize of {PROJECT} failed**")


@needs_pg
def test_the_job_applies_the_review_through_the_route_that_reads_the_query(review, tmp_path):
    db = review.db
    configured(review)
    ctx = SimpleNamespace(owner_id=user_id(db, OWNER), owner=OWNER, project=PROJECT, agent_run_id=None)
    body: dict = {}
    review.client.portal.call(partial(kg_passes._apply, review.client.app.state.engine, ctx, None, tmp_path, body))
    assert "numbers" in body["decisions"], body
