import errno
import sys
import threading
from pathlib import Path
from dataclasses import dataclass, field

import pytest

pytest.importorskip("sqlalchemy")

from evo_agents.hub.kg.build import build as kg_build
from evo_agents.kg import build as kg_build_module
from evo_agents.kg import checkpoint as kg_checkpoint
from evo_agents.kg.build import build_rows
from evo_agents.kg.checkpoint import Checkpoint
from evo_agents.kg.sync import sync_project
from tests.kg.conftest import doc, fake_project, kg_env  # noqa: F401 (fixtures)


@dataclass(frozen=True)
class Rows:
    name: str
    rows: tuple = ()
    by_id: dict = field(default_factory=dict)


class WorkerKilled(BaseException):
    pass


def test_a_checkpoint_reads_back_what_was_kept_under_its_key_only(tmp_path, monkeypatch):
    monkeypatch.setattr(kg_checkpoint, "CHUNK", 3)
    shared = {"same": "object"}
    rows = Rows("graph", tuple((i, f"node {i}", shared) for i in range(10)), {f"n{i}": [i] for i in range(7)})
    kept = Checkpoint(tmp_path, "sha256:a")
    kept.save("rows", {"rows": rows, "outbox": [{"ask": 1}], "small": (1, 2)})

    found = Checkpoint(tmp_path, "sha256:a").load("rows")
    assert found == {"rows": rows, "outbox": [{"ask": 1}], "small": (1, 2)}
    assert isinstance(found["rows"], Rows) and found["rows"].rows[9][2] == shared

    other = Checkpoint(tmp_path, "sha256:b")
    assert other.load("rows") is None and other.loaded == []
    assert not (tmp_path / f"rows{kg_checkpoint.SUFFIX}").exists()


def test_a_value_that_cannot_be_kept_leaves_no_checkpoint_and_no_failure(tmp_path):
    kept = Checkpoint(tmp_path, "sha256:a")
    kept.save("rows", {"rows": Rows("graph"), "lock": threading.Lock()})
    assert kept.load("rows") is None
    assert list(tmp_path.iterdir()) == []


@dataclass(frozen=True)
class RowsWithMore:
    name: str
    rows: tuple = ()
    by_id: dict = field(default_factory=dict)
    added: int = 0


def test_a_checkpoint_of_a_class_whose_fields_changed_is_not_read(tmp_path, monkeypatch):
    Checkpoint(tmp_path, "sha256:a").save("rows", {"rows": Rows("graph")})
    monkeypatch.setattr(sys.modules[__name__], "Rows", RowsWithMore)
    assert Checkpoint(tmp_path, "sha256:a").load("rows") is None
    assert not (tmp_path / f"rows{kg_checkpoint.SUFFIX}").exists()


def test_a_build_stopped_after_its_pipeline_is_taken_over_from_its_checkpoint(fake_project, monkeypatch):
    project, fake = fake_project
    fake.set(items=[doc("guide", "# Guide\n\nHow the app works, see setup.\n"), doc("setup", "# Setup\n\nRun it.\n")])
    assert all(r.ok for r in sync_project(project))
    _, clean = build_rows(project)
    inputs = kg_build.BuildInputs(1, project.name, {}, [])
    checkpoint = kg_build.build_checkpoint(project, inputs)
    original_review = kg_build_module.add_review

    def killed(*args, **kwargs):
        raise WorkerKilled

    monkeypatch.setattr(kg_build_module, "add_review", killed)
    with pytest.raises(WorkerKilled):
        kg_build.build_graph(project, checkpoint=checkpoint)
    monkeypatch.setattr(kg_build_module, "add_review", original_review)
    ran = []
    original_pipeline = kg_build_module.run_pipeline

    def counted(*args, **kwargs):
        ran.append(1)
        return original_pipeline(*args, **kwargs)

    monkeypatch.setattr(kg_build_module, "run_pipeline", counted)

    taking_over = kg_build.build_checkpoint(project, inputs)
    rows, report = kg_build.build_graph(project, checkpoint=taking_over)
    assert ran == [] and taking_over.loaded == [kg_build_module.PIPELINE]
    assert report.ok and rows.content_hash == clean.content_hash

    fake.set(items=[doc("guide", "# Guide\n\nEdited.\n"), doc("setup", "# Setup\n\nRun it.\n")])
    assert all(r.ok for r in sync_project(project))
    changed = kg_build.build_checkpoint(project, inputs)
    assert changed.key != taking_over.key
    rows, report = kg_build.build_graph(project, checkpoint=changed)
    assert ran == [1] and changed.loaded == []
    assert report.ok and rows.content_hash != clean.content_hash


def test_the_key_of_a_checkpoint_follows_every_input_of_the_graph(fake_project):
    project, fake = fake_project
    fake.set(items=[doc("guide", "# Guide\n\nHow the app works.\n")])
    assert all(r.ok for r in sync_project(project))
    inputs = kg_build.BuildInputs(1, project.name, {}, [])
    key = kg_build.build_checkpoint(project, inputs).key
    assert kg_build.build_checkpoint(project, inputs).key == key
    for changed in (
        kg_build.BuildInputs(1, project.name, {}, [], answers=["sha256:answer"]),
        kg_build.BuildInputs(1, project.name, {}, [], maps=["sha256:map"]),
        kg_build.BuildInputs(1, project.name, {}, [], extract_entities=True),
        kg_build.BuildInputs(1, project.name, {}, [], entities_offline=True),
        kg_build.BuildInputs(1, project.name, {}, [], keys={"ENTITY_KEY": "never in the key"}),
    ):
        assert kg_build.build_checkpoint(project, changed).key != key


def _denied():
    def fail(self, *args, **kwargs):
        raise OSError(errno.EACCES, "denied")

    return fail


def test_a_checkpoint_directory_that_cannot_be_made_does_not_fail_the_save(tmp_path, monkeypatch):
    def full(self, *args, **kwargs):
        raise OSError(errno.ENOSPC, "no space left")

    monkeypatch.setattr(Path, "mkdir", full)
    Checkpoint(tmp_path / "cache", "sha256:a").save("rows", {"rows": Rows("graph")})
    assert not (tmp_path / "cache").exists()


def test_a_stale_temp_file_that_cannot_be_removed_does_not_fail_the_save(tmp_path, monkeypatch):
    (tmp_path / f".rows{kg_checkpoint.SUFFIX}.old.tmp").write_bytes(b"x")
    monkeypatch.setattr(Path, "unlink", _denied())
    Checkpoint(tmp_path, "sha256:a").save("rows", {"rows": Rows("graph")})
    monkeypatch.undo()
    assert Checkpoint(tmp_path, "sha256:a").load("rows") is None


def test_a_failed_write_whose_cleanup_is_denied_does_not_fail_the_save(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "unlink", _denied())
    Checkpoint(tmp_path, "sha256:a").save("rows", {"rows": Rows("graph"), "lock": threading.Lock()})


def test_an_invalid_checkpoint_that_cannot_be_removed_is_a_cache_miss(tmp_path, monkeypatch):
    (tmp_path / f"rows{kg_checkpoint.SUFFIX}").write_bytes(b"not gzip")
    monkeypatch.setattr(Path, "unlink", _denied())
    checkpoint = Checkpoint(tmp_path, "sha256:a")
    assert checkpoint.load("rows") is None and checkpoint.loaded == []


def test_a_checkpoint_that_cannot_be_checked_for_a_file_is_a_cache_miss(tmp_path, monkeypatch):
    Checkpoint(tmp_path, "sha256:a").save("rows", {"rows": Rows("graph")})
    monkeypatch.setattr(Path, "is_file", _denied())
    checkpoint = Checkpoint(tmp_path, "sha256:a")
    assert checkpoint.load("rows") is None and checkpoint.loaded == []


def test_a_checkpoint_error_that_is_not_a_file_error_is_raised(tmp_path, monkeypatch):
    def broken(self, *args, **kwargs):
        raise RuntimeError("not a file error")

    monkeypatch.setattr(Path, "is_file", broken)
    with pytest.raises(RuntimeError, match="not a file error"):
        Checkpoint(tmp_path, "sha256:a").load("rows")


def test_a_pipeline_error_is_raised_whatever_the_checkpoint_does(fake_project, monkeypatch):
    project, fake = fake_project
    fake.set(items=[doc("guide", "# Guide\n\nHow the app works.\n")])
    assert all(r.ok for r in sync_project(project))
    checkpoint = kg_build.build_checkpoint(project, kg_build.BuildInputs(1, project.name, {}, []))

    def broken(*args, **kwargs):
        raise RuntimeError("pipeline failed")

    monkeypatch.setattr(kg_build_module, "run_pipeline", broken)
    with pytest.raises(RuntimeError, match="pipeline failed"):
        kg_build.build_graph(project, checkpoint=checkpoint)
