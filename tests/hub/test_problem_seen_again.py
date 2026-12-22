from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("sqlalchemy")

from evo_agents.hub import problems
from evo_agents.hub.cli.problem import ProblemList, ProblemShow
from evo_agents.hub.server.mcp.text import problem_line, problem_lines
from tests.hub import pg
from tests.hub.test_problem_evidence import LINE
from tests.hub.test_problems import NIGHT, _close, _get, _put

needs_pg = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)
START = datetime(2026, 12, 1, tzinfo=UTC)

if pg.DSN:
    from evo_agents.hub.server.base.unit_of_work import UnitOfWork
    from evo_agents.hub.server.problem_evidence import ProblemEvidenceWrite, add_lines
    from evo_agents.hub.server.problems import service as problem_service
    from tests.hub.test_autonomy_policy import GRANTS, _registered, hub  # noqa: F401 (hub is a fixture)
    from tests.hub.test_plans import PROJECT


def _at(hours: int) -> datetime:
    return START + timedelta(hours=hours)


def _revisions(*statuses: str) -> list[dict]:
    return [{"status": status, "created_at": _at(at)} for at, status in enumerate(statuses)]


def _lines(*hours: int) -> list[dict]:
    return [{"number": number, "added_at": _at(hour)} for number, hour in enumerate(hours, start=1)]


def test_the_newest_close_is_the_revision_that_set_solved_after_another_status():
    assert problems.solved_at(_revisions("open")) is None
    assert problems.solved_at(_revisions("open", "solved")) == _at(1)
    assert problems.solved_at(_revisions("open", "solved", "solved")) == _at(1)
    assert problems.solved_at(_revisions("open", "solved", "open", "solved")) == _at(3)
    assert problems.solved_at(_revisions("open", "solved", "open")) is None
    assert problems.solved_at(_revisions("open", "solved", "dropped")) is None
    assert problems.solved_at(_revisions("open", "dropped", "solved")) == _at(2)


def test_seen_again_counts_the_lines_added_after_the_close_alone():
    assert problems.seen_again(None, _lines(5)) is None
    assert problems.seen_again(_at(3), _lines(1, 2)) is None
    assert problems.seen_again(_at(3), _lines(1, 3)) is None
    again = problems.seen_again(_at(3), _lines(1, 4, 6))
    assert again == {"closed_at": _at(3), "count": 2, "first": "E-2", "first_at": _at(4)}
    text = problems.seen_again_text({"seen_again": again})
    assert text == "seen again: 2 lines of evidence since it was solved, the first E-2"
    assert problems.seen_again_text({"seen_again": None}) == ""


def test_the_mcp_text_of_a_problem_says_it_was_seen_again():
    problem = {
        "code": "P-1",
        "revision": 2,
        "statement": "s",
        "who": "w",
        "when": "n",
        "workaround": "k",
        "metric": None,
        "rank": 1,
        "owner": "mira",
        "status": "solved",
        "close_reason": "fixed",
        "goals": [],
        "claims": [],
        "plans": [],
        "seen_again": {"closed_at": "2026-12-01", "count": 1, "first": "E-3", "first_at": "2026-12-02"},
    }
    assert "seen again: 1 line of evidence since it was solved, the first E-3" in problem_line(problem)
    assert any(line.startswith("seen again: 1 line") for line in problem_lines("northwind", problem))
    quiet = {**problem, "seen_again": None}
    assert "seen again" not in problem_line(quiet)
    assert not any("seen again" in line for line in problem_lines("northwind", quiet))
    cli = {**problem, "project": "northwind", "note": None, "created_by": "mira", "created_at": "2026-12-01T00:00:00Z"}
    cli["seen_again"] = {**problem["seen_again"], "first_at": "2026-12-02T08:00:00Z"}
    assert ProblemList().row(cli)[1] == "solved, seen again 1"
    assert any(line.strip().startswith("seen again: 1 line") for line in ProblemShow().lines(cli))
    assert ProblemList().row({**cli, "seen_again": None})[1] == "solved"


@needs_pg
def test_a_solved_problem_reports_the_evidence_added_after_its_newest_close(hub, hub_db):
    def add(ref: str, uri: str):
        body = {**LINE, "source_uri": uri}
        posted = hub.client.post(
            f"/v1/projects/{PROJECT}/problems/{ref}/evidence", json=body, headers=hub.headers["owner"]
        )
        assert posted.status_code == 201, posted.text
        return posted.json()["code"]

    def seen(ref: str):
        shown = _get(hub, "reader", f"/{ref}")
        listed = {problem["code"]: problem for problem in _get(hub, "reader")}
        assert listed[ref]["seen_again"] == shown["seen_again"]
        return shown["seen_again"]

    assert _put(hub, "owner", "P-1", NIGHT).status_code == 200
    add("P-1", "hub://northwind/chats/1")
    assert seen("P-1") is None
    closed = _close(hub, "owner", "P-1", {"status": "solved", "reason": "plans start at night"})
    assert closed.status_code == 200 and closed.json()["seen_again"] is None
    assert seen("P-1") is None

    after = add("P-1", "hub://northwind/chats/2")
    again = seen("P-1")
    assert (again["count"], again["first"]) == (1, after)
    assert again["closed_at"] == closed.json()["created_at"]
    assert _get(hub, "reader", "/P-1")["evidence_count"] == 2

    edited = _put(hub, "owner", "P-1", {**NIGHT, "status": "solved", "close_reason": "plans start at night", "rank": 3})
    assert edited.status_code == 200 and edited.json()["seen_again"]["first"] == after
    assert _get(hub, "reader", "/P-1?revision=2")["seen_again"]["first"] == after
    assert _get(hub, "reader", "/P-1?revision=1")["seen_again"] is None

    reopened = _put(hub, "owner", "P-1", {**NIGHT, "rank": 3})
    assert reopened.status_code == 200 and reopened.json()["status"] == "open"
    assert seen("P-1") is None
    assert _close(hub, "owner", "P-1", {"status": "solved", "reason": "a second fix"}).status_code == 200
    assert seen("P-1") is None
    latest = add("P-1", "hub://northwind/chats/3")
    again = seen("P-1")
    assert (again["count"], again["first"]) == (1, latest)
    assert _get(hub, "reader", "/P-1")["status"] == "solved"

    assert _put(hub, "owner", "P-2", {**NIGHT, "statement": "Exports time out"}).status_code == 200
    assert _close(hub, "owner", "P-2", {"status": "dropped", "reason": "nobody uses exports"}).status_code == 200
    add("P-2", "hub://northwind/chats/4")
    assert seen("P-2") is None
    assert _get(hub, "reader", "/P-2")["status"] == "dropped"

    assert _put(hub, "owner", "P-3", {**NIGHT, "statement": "Search misses old names"}).status_code == 200
    add("P-3", "hub://northwind/chats/5")
    assert seen("P-3") is None


def _add(hub, ref: str, uri: str):
    posted = hub.client.post(
        f"/v1/projects/{PROJECT}/problems/{ref}/evidence",
        json={**LINE, "source_uri": uri},
        headers=hub.headers["owner"],
    )
    assert posted.status_code == 201, posted.text
    return posted.json()["code"]


@needs_pg
def test_a_line_whose_transaction_began_before_a_close_but_was_written_after_it_counts(hub, hub_db, monkeypatch):
    assert _put(hub, "owner", "P-1", NIGHT).status_code == 200
    writer = problem_service.writer

    async def close_meanwhile(conn, user, project):
        access = await writer(conn, user, project)
        async with UnitOfWork(conn.engine) as other:
            held = await problem_service.one(other, access, "P-1")
            closed = problem_service.closing(held, "solved", "plans start at night", None, None)
            await problem_service.write(other, user, access, "P-1", closed)
        return access

    monkeypatch.setattr(problem_service, "writer", close_meanwhile)
    code = _add(hub, "P-1", "hub://northwind/chats/2")
    shown = _get(hub, "reader", "/P-1")
    assert shown["status"] == "solved"
    assert (shown["seen_again"]["count"], shown["seen_again"]["first"]) == (1, code)


@needs_pg
def test_a_line_written_before_a_close_whose_transaction_began_earlier_does_not_count(hub, hub_db, monkeypatch):
    assert _put(hub, "owner", "P-1", NIGHT).status_code == 200
    write = problem_service.write

    async def add_meanwhile(conn, user, access, ref, body):
        async with UnitOfWork(conn.engine) as other:
            await problem_service.lock(other, access.project_id)
            held = await problem_service.one(other, access, ref)
            line = ProblemEvidenceWrite(**{**LINE, "source_uri": "hub://northwind/chats/2"})
            await add_lines(other, user, access, held.id, [line])
        return await write(conn, user, access, ref, body)

    monkeypatch.setattr(problem_service, "write", add_meanwhile)
    closed = _close(hub, "owner", "P-1", {"status": "solved", "reason": "plans start at night"})
    assert closed.status_code == 200, closed.text
    shown = _get(hub, "reader", "/P-1")
    assert (shown["status"], shown["evidence_count"], shown["seen_again"]) == ("solved", 1, None)


@needs_pg
def test_a_line_written_in_the_transaction_of_the_close_does_not_count(hub, hub_db, monkeypatch):
    assert _put(hub, "owner", "P-1", NIGHT).status_code == 200
    write = problem_service.write

    async def add_with_it(conn, user, access, ref, body):
        written = await write(conn, user, access, ref, body)
        held = await problem_service.one(conn, access, ref)
        line = ProblemEvidenceWrite(**{**LINE, "source_uri": "hub://northwind/chats/2"})
        await add_lines(conn, user, access, held.id, [line])
        return written

    monkeypatch.setattr(problem_service, "write", add_with_it)
    assert _close(hub, "owner", "P-1", {"status": "solved", "reason": "plans start at night"}).status_code == 200
    shown = _get(hub, "reader", "/P-1")
    assert (shown["status"], shown["evidence_count"], shown["seen_again"]) == ("solved", 1, None)
