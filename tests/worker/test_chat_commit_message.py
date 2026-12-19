from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")

from evo_agents.worker.runner import push  # noqa: E402
from tests.worker.test_commit_author import (  # noqa: E402
    DEFAULT,
    TRAILER,
    fake_run,
    head,
    plain_git,  # noqa: F401
    repository,
    spec,
)

MARKERS = ("Northwind room zq81", "Xin chào, đây là tin nhắn bí mật\nsecond line zq82", "resumed answer zq83")


def log_text(path: Path) -> str:
    return subprocess.run(["git", "log", "--format=%B"], cwd=path, check=True, capture_output=True, text=True).stdout


def chat_commit(path: Path, title: str, **extra) -> str:
    (path / "README.md").write_text("changed\n", encoding="utf-8")
    run = fake_run(spec(kind="chat", **extra))
    run.title = title
    assert asyncio.run(push.commit(run, path)) is True
    return head(path)["body"]


def test_chat_commit_message_ignores_the_title_and_holds_no_chat_text(tmp_path):
    bodies = []
    for index, title in enumerate(MARKERS):
        (tmp_path / str(index)).mkdir()
        path = repository(tmp_path / str(index))
        bodies.append(chat_commit(path, f"@ea-dev in {title}", profile=DEFAULT))
        text = log_text(path)
        assert "zq8" not in text and "đây" not in text and "second line" not in text
    assert bodies[0] == bodies[1] == bodies[2]
    assert bodies[0] == f"run #7: {push.CHAT_SUBJECT}\n\n{TRAILER}\nEvo-Agent: claude"


def test_chat_commit_without_a_profile_and_resumed_turn_carry_the_fixed_subject(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    bare = chat_commit(repository(tmp_path / "a"), MARKERS[0])
    resumed = chat_commit(repository(tmp_path / "b"), "resume: " + MARKERS[2], resumed=True)
    assert bare == f"run #7: {push.CHAT_SUBJECT}"
    assert resumed == bare


def test_chat_commit_keeps_the_agent_identity(tmp_path):
    path = repository(tmp_path)
    chat_commit(path, MARKERS[0], profile=DEFAULT)
    assert head(path)["author"] == ("Claude", "claude@agents.omelet.tech")


def test_chat_commit_of_a_clean_repo_makes_no_commit(tmp_path):
    path = repository(tmp_path)
    before = log_text(path)
    run = fake_run(spec(kind="chat", profile=DEFAULT))
    run.title = MARKERS[0]
    assert asyncio.run(push.commit(run, path)) is False
    assert log_text(path) == before


@pytest.mark.parametrize("kind", ["step", "plan"])
def test_step_and_plan_commit_keep_their_business_title(tmp_path, kind):
    path = repository(tmp_path)
    (path / "README.md").write_text("changed\n", encoding="utf-8")
    assert asyncio.run(push.commit(fake_run(spec(kind=kind)), path)) is True
    assert head(path)["body"] == "run #7: fix the docs"
