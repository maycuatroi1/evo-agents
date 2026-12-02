"""A holdout question pushed without answers keeps the stored answers of its id (``put_set``): a pull strips the
holdout answers, so a set pushed from a pull must not erase them. Runs without Postgres: the unit of work, the
project access and the repository are replaced."""

import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy")

from evo_agents.hub.server.kg.models.eval_sets import EvalSetBody
from evo_agents.hub.server.kg.service import eval_sets as service
from evo_agents.kg.eval.core import HOLDOUT, TUNE, split_of


def ids_of(split: str, n: int) -> list[str]:
    return [i for i in (f"q{k}" for k in range(500)) if split_of(i) == split][:n]


HOLD, TUNE_ID = ids_of(HOLDOUT, 2), ids_of(TUNE, 1)[0]


def stored():
    return [
        {"id": HOLD[0], "question": "a", "type": "identifier", "files": ["a.py"], "nodes": ["n:a"]},
        {"id": HOLD[1], "question": "b", "type": "identifier", "files": ["b.py"]},
        {"id": TUNE_ID, "question": "t", "type": "identifier", "files": ["t.py"]},
    ]


def test_carry_keeps_stored_holdout_answers():
    sent = [
        {"id": HOLD[0], "question": "a2", "type": "identifier"},
        {"id": HOLD[1], "question": "b", "type": "identifier", "files": ["new.py"]},
        {"id": TUNE_ID, "question": "t", "type": "identifier"},
        {"id": "fresh", "question": "f", "type": "identifier"},
    ]
    out = service.carry_holdout_answers(sent, stored())
    assert out[0]["files"] == ["a.py"] and out[0]["nodes"] == ["n:a"] and out[0]["question"] == "a2"
    assert out[1]["files"] == ["new.py"]  # sent with answers: not replaced
    assert "files" not in out[2]  # a tune question is not carried
    assert "files" not in out[3]  # no stored question of the id
    assert "files" not in sent[0]  # the input is not changed


def test_put_set_stores_carried_answers(monkeypatch):
    added = []

    class UoW:
        def __init__(self, engine): ...
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *exc):
            return False

    async def access(conn, user, project):
        return SimpleNamespace(role="owner", name=project, project_id=1)

    async def noop(*a, **k): ...

    async def latest(conn, project_id, version=None):
        return SimpleNamespace(version=2, name="s", digest="old", questions=stored())

    async def add(conn, project_id, version, name, entries, digest, user_id):
        added.append((version, entries))

    monkeypatch.setattr(service, "UnitOfWork", UoW)
    monkeypatch.setattr(service, "project_access", access)
    monkeypatch.setattr(service, "holds", lambda role, need: True)
    monkeypatch.setattr(service.repository, "lock_project", noop)
    monkeypatch.setattr(service.repository, "latest_row", latest)
    monkeypatch.setattr(service.repository, "add_set", add)
    monkeypatch.setattr(service.audit, "record", noop)
    body = EvalSetBody(set="s", questions=[{"id": HOLD[0], "question": "a", "type": "identifier"}])
    user = SimpleNamespace(user_id=1, token_id=None)
    out = asyncio.run(service.put_set(None, user, "p", body))
    assert out.version == 3 and out.created and out.holdout == 1
    assert added[0][1][0]["files"] == ["a.py"] and added[0][1][0]["nodes"] == ["n:a"]
