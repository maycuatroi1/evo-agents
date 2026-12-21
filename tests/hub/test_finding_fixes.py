from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

pytest.importorskip("procrastinate", reason="needs the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub import jobs
from evo_agents.hub.server import finding_fixes
from evo_agents.hub.server.runs.service.earlier import finding_status
from evo_agents.hub.worker import queue
from tests.hub import pg


def test_a_standalone_resolution_line_fixes_the_curator_findings_it_names():
    texts = [
        "Fixes Curator findings #587/#588",
        "Fixes Curator findings #600 / #601",
        "~~~\nFixes Curator finding #7\n```\nstill code\n~~~\nFixes Curator finding #602",
        "The run ended early.\n\nFixes Curator findings #527, #546, and #564.\nCloses: curator finding #563\n",
        "resolved curator finding #12 & #13",
        "This is not a hack.\r\n  Fixed Curator finding #20\r\n",
    ]
    assert finding_fixes.named(texts) == {12, 13, 20, 527, 546, 563, 564, 587, 588, 600, 601, 602}


@pytest.mark.parametrize(
    "text",
    [
        "Does not fix Curator finding #7",
        "Doesn't fix Curator finding #7",
        "This won't close Curator finding #7",
        "Not yet fixed: Curator finding #7",
        "Partially fixes Curator finding #7",
        "Follow-up for Curator finding #7, still open",
        "Curator finding #7 remains unresolved",
        "Fixes Curator finding #7, still open",
        "Fixes Curator finding #7 in part",
        "Curator finding #7: shorter docs",
        "[Digital Worker] Fixes Curator finding #7: shorter docs",
        "Ops queue: one batch (Curator finding #7)",
        "Unfixed Curator finding #7",
        "How do I fix Curator finding #7?",
        "> Fixes Curator finding #7",
        "Example: `Fixes Curator finding #7`",
        "`Fixes Curator finding #7`",
        "To fix Curator finding #7, a later PR is needed.",
        "Example:\n```\nFixes Curator finding #7\n```",
        "~~~text\nFixes Curator finding #7\n~~~",
        "~~~\n```\nFixes Curator finding #7\n~~~",
        "Example:\n\n    Fixes Curator finding #7",
        "\tFixes Curator finding #7",
        "- Fixes Curator finding #7",
        "Fixes SRS finding #7",
        "Fixes proposal #51, finding #7",
        "Judge finding F7",
    ],
)
def test_a_mention_that_is_not_a_standalone_resolution_line_fixes_nothing(text):
    assert finding_fixes.named([text, None]) == set()


def test_only_a_pull_request_merged_into_the_default_branch_counts():
    merged = {"merged_at": "2026-12-20T08:00:00Z", "base": {"ref": "main", "repo": {"default_branch": "main"}}}
    assert finding_fixes.merged_into_default(merged)
    assert not finding_fixes.merged_into_default({**merged, "merged_at": None})
    assert not finding_fixes.merged_into_default({**merged, "base": {"ref": "release", "repo": merged["base"]["repo"]}})
    assert finding_fixes.merged_into_default({**merged, "base": {"ref": "trunk"}}, "trunk")
    assert not finding_fixes.merged_into_default({**merged, "base": {"ref": "trunk"}})


def test_a_fix_moves_only_an_open_or_proposed_finding():
    assert finding_status([], fixed=True) == "fixed"
    assert finding_status(["proposed"], fixed=True) == "fixed"
    for status in ("merged", "kept", "rejected", "reverted"):
        assert finding_status([status], fixed=True) == status
    assert finding_status([], fixed=False) == "open"


def test_the_job_reads_merged_pull_requests_every_ten_minutes_one_pass_at_a_time():
    periodic = {item.task.name: item for item in queue.periodic_registry.periodic_tasks.values()}
    assert periodic[jobs.FINDING_FIXES].cron == "*/10 * * * *"
    task = queue.tasks[jobs.FINDING_FIXES]
    assert task.queueing_lock == task.lock == jobs.FINDING_FIXES == "curator.finding_fixes"


def test_a_hub_without_a_github_app_reads_nothing():
    assert asyncio.run(finding_fixes.read_fixes(None, None)) == {
        "repos": 0,
        "recorded": 0,
        "read_in_full": 0,
        "cursor_initialised": 0,
        "page_cap_hit": 0,
        "api_error": 0,
    }


if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

import psycopg  # noqa: E402
from sqlalchemy import insert, select  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from evo_agents.hub.server.forge.models.github import GitHubUnavailable  # noqa: E402
from evo_agents.hub.server.merge.models.pulls import Truncated  # noqa: E402
from evo_agents.hub.server.merge.service import pulls  # noqa: E402
from evo_agents.hub.tables import core as tables  # noqa: E402
from tests.hub.live import sql  # noqa: E402
from tests.hub.test_history_runs import lab  # noqa: E402, F401 (lab is a fixture)
from tests.hub.test_playbook import earlier_of, first_night  # noqa: E402
from tests.hub.test_runs import PROJECT  # noqa: E402

REPO = "northwind/lumen-app"
MERGED_AT = "2026-12-20T08:00:00Z"


def pull(number: int, title: str, *, body: str = "", base: str = "main", merged: bool = True, state: str = "closed"):
    return {
        "number": number,
        "title": title,
        "body": body,
        "state": state,
        "html_url": f"https://github.com/{REPO}/pull/{number}",
        "merge_commit_sha": f"{number:040d}",
        "merged_at": MERGED_AT if merged else None,
        "updated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "base": {"ref": base, "repo": {"default_branch": "main"}},
    }


class FakeGitHub:
    def __init__(self, listed: list[dict], commits: dict[int, list[str]], refused: Exception | None = None):
        self.listed, self.commits, self.read, self.refused = listed, commits, [], refused

    async def with_token(self, app, owner, repo, use, call):
        assert (owner, repo, use) == ("northwind", "lumen-app", "merged")
        return await call("token")

    async def updated_pulls(self, app, token, owner, repo, since, *, pages):
        assert pages == finding_fixes.READ_PAGES
        self.read.append(since)
        if self.refused is not None:
            raise self.refused
        return self.listed

    async def pull_commits(self, app, token, owner, repo, number):
        return [{"commit": {"message": message}} for message in self.commits.get(number, [])]


def outcome(*, recorded=0, read_in_full=0, cursor_initialised=0, page_cap_hit=0, api_error=0):
    return {
        "repos": 1,
        "recorded": recorded,
        "read_in_full": read_in_full,
        "cursor_initialised": cursor_initialised,
        "page_cap_hit": page_cap_hit,
        "api_error": api_error,
    }


def project_id_of(lab, name: str = PROJECT) -> int:
    p = tables.projects
    return sql(lab.db, select(p.c.id).where(p.c.name == name))[0][0]


def other_project_finding(lab, like: dict) -> int:
    p, f = tables.projects, tables.findings
    copied = [c for c in p.c if c.name not in ("id", "name")]
    (row,) = sql(lab.db, select(*copied).where(p.c.name == PROJECT))
    values = {**dict(zip([c.name for c in copied], row, strict=True)), "name": "lumen-ops"}
    other = sql(lab.db, insert(p).values(**values).returning(p.c.id))[0][0]
    kept = ("run_id", "lens", "severity", "title", "evidence", "label")
    (found,) = sql(lab.db, select(*(f.c[name] for name in kept)).where(f.c.id == like["id"]))
    values = {**dict(zip(kept, found, strict=True)), "project_id": other}
    return sql(lab.db, insert(f).values(**values).returning(f.c.id))[0][0]


def read_twice(lab, fake: FakeGitHub, monkeypatch) -> list[dict]:
    monkeypatch.setattr(pulls, "with_token", fake.with_token)
    monkeypatch.setattr(pulls, "updated_pulls", fake.updated_pulls)
    monkeypatch.setattr(pulls, "pull_commits", fake.pull_commits)

    async def main():
        engine = create_async_engine(
            "postgresql+psycopg://",
            poolclass=NullPool,
            async_creator=lambda: psycopg.AsyncConnection.connect(lab.db.dsn),
        )
        try:
            return [await finding_fixes.read_fixes(engine, object()), await finding_fixes.read_fixes(engine, object())]
        finally:
            await engine.dispose()

    return asyncio.run(main())


def test_a_merged_pull_request_naming_a_finding_moves_it_out_of_open_with_its_link(lab, monkeypatch):
    first = first_night(lab)
    closed, left = first["closed"], first["left"]
    elsewhere = other_project_finding(lab, left)
    project_id = project_id_of(lab)
    r = tables.project_repos
    sql(
        lab.db,
        insert(r).values(
            project_id=project_id, name="lumen-app", origin=f"https://github.com/{REPO}.git", default_branch="main"
        ),
    )
    unknown = elsewhere + 1000
    fake = FakeGitHub(
        [
            pull(11, "Shorter docs", body=f"Fixes Curator finding #{left['id']}"),
            pull(12, "Again", body=f"Fixes Curator finding #{left['id']}", merged=False),
            pull(13, "On a branch", body=f"Fixes Curator finding #{left['id']}", base="release"),
            pull(14, 'Revert "Shorter docs"', body=f"Fixes Curator finding #{left['id']}"),
            pull(15, "Mixed", body=f"Fixes Curator findings #{elsewhere}, #{unknown}"),
            pull(16, "Prompt rules", body="no finding named"),
            pull(17, "Pull first", body=f"Closes Curator finding #{closed['id']}"),
            pull(18, "Open", body=f"Fixes Curator finding #{left['id']}", merged=False, state="open"),
            pull(19, f"Does not fix Curator finding #{left['id']}", body=f"Curator finding #{left['id']} remains open"),
            pull(20, "Docs", body=f"Follow-up for Curator finding #{left['id']}, still open"),
            pull(
                21,
                f"Fixes Curator finding #{left['id']}: quoted",
                body=f"> Fixes Curator finding #{left['id']}\n```\nFixes Curator finding #{left['id']}\n```",
            ),
        ],
        {
            16: [f"Keep the docs short\n\nFixes Curator finding #{left['id']}"],
            20: [f"Partially fixes Curator finding #{left['id']}"],
        },
    )
    first_read, second_read = read_twice(lab, fake, monkeypatch)
    assert first_read == outcome(cursor_initialised=1) and len(fake.read) == 1
    assert second_read == outcome(recorded=3, read_in_full=1)
    assert fake.read[0] < datetime.now(UTC) - finding_fixes.READ_OVERLAP + timedelta(seconds=5)

    x = tables.finding_fixes
    stored = sql(lab.db, select(x.c.project_id, x.c.finding_id, x.c.repo, x.c.number).order_by(x.c.id))
    assert sorted(stored) == sorted(
        [(project_id, left["id"], REPO, 11), (project_id, left["id"], REPO, 16), (project_id, closed["id"], REPO, 17)]
    )

    shown = {item["id"]: item for item in earlier_of(lab)["findings"]}
    assert (shown[left["id"]]["status"], shown[left["id"]]["closed"]) == ("fixed", True)
    assert [(fix["repo"], fix["number"], fix["url"]) for fix in shown[left["id"]]["fixed_by"]] == [
        (REPO, 11, f"https://github.com/{REPO}/pull/11"),
        (REPO, 16, f"https://github.com/{REPO}/pull/16"),
    ]
    assert shown[closed["id"]]["status"] == "rejected"
    assert [fix["number"] for fix in shown[closed["id"]]["fixed_by"]] == [17]
    assert earlier_of(lab, status="open")["findings"] == []
    assert [item["id"] for item in earlier_of(lab, status="fixed")["findings"]] == [left["id"]]

    listed = lab.client.get(f"/v1/projects/{PROJECT}/curator/findings", headers=lab.headers["owner"]).json()
    by_id = {item["id"]: item for item in listed["findings"]}
    assert [fix["number"] for fix in by_id[left["id"]]["fixed_by"]] == [11, 16]
    one = lab.client.get(f"/v1/projects/{PROJECT}/curator/findings/{left['id']}", headers=lab.headers["owner"])
    assert [fix["number"] for fix in one.json()["fixed_by"]] == [11, 16]


def test_a_repo_read_once_records_nothing_of_the_pull_requests_merged_before(lab, monkeypatch):
    first = first_night(lab)
    left = first["left"]
    r = tables.project_repos
    sql(
        lab.db,
        insert(r).values(
            project_id=project_id_of(lab),
            name="lumen-app",
            origin=f"https://github.com/{REPO}.git",
            default_branch="main",
        ),
    )
    fake = FakeGitHub([], {})
    assert read_twice(lab, fake, monkeypatch) == [outcome(cursor_initialised=1), outcome(read_in_full=1)]
    assert len(fake.read) == 1
    shown = {item["id"]: item for item in earlier_of(lab)["findings"]}
    assert (shown[left["id"]]["status"], shown[left["id"]]["fixed_by"]) == ("open", [])


def test_a_window_of_more_pull_requests_than_one_listing_holds_is_read_to_its_end(lab, monkeypatch):
    first = first_night(lab)
    left = first["left"]
    project_id = project_id_of(lab)
    r = tables.project_repos
    sql(
        lab.db,
        insert(r).values(
            project_id=project_id, name="lumen-app", origin=f"https://github.com/{REPO}.git", default_branch="main"
        ),
    )
    listed = [pull(number, "Busy repo", merged=False, state="open") for number in range(1000, 1349)]
    listed.append(pull(1349, "Oldest of the window", body=f"Fixes Curator finding #{left['id']}"))
    fake = FakeGitHub([], {})
    asked = []

    async def api(app, token, method, path, doing, params):
        asked.append(params["page"])
        page = listed[(params["page"] - 1) * pulls.PAGE : params["page"] * pulls.PAGE]
        return SimpleNamespace(status_code=200, json=lambda: page)

    monkeypatch.setattr(pulls, "_api", api)
    real = pulls.updated_pulls
    fake.updated_pulls = lambda *args, **kwargs: real(*args, **kwargs)
    assert read_twice(lab, fake, monkeypatch) == [outcome(cursor_initialised=1), outcome(recorded=1, read_in_full=1)]
    assert asked == [1, 2, 3, 4]
    x = tables.finding_fixes
    assert sql(lab.db, select(x.c.finding_id, x.c.number)) == [(left["id"], 1349)]


def test_a_read_github_refuses_leaves_the_cursor_so_nothing_is_dropped(lab, monkeypatch):
    first_night(lab)
    project_id = project_id_of(lab)
    r = tables.project_repos
    sql(
        lab.db,
        insert(r).values(
            project_id=project_id, name="lumen-app", origin=f"https://github.com/{REPO}.git", default_branch="main"
        ),
    )
    fake = FakeGitHub([], {}, refused=Truncated("GitHub lists more than 5000 pull requests"))
    assert read_twice(lab, fake, monkeypatch) == [outcome(cursor_initialised=1), outcome(page_cap_hit=1)]
    c = tables.finding_fix_reads
    ((until,),) = sql(lab.db, select(c.c.read_until).where(c.c.project_id == project_id, c.c.repo == REPO))
    assert until == fake.read[0] + finding_fixes.READ_OVERLAP


def watch_repo(lab) -> int:
    project_id = project_id_of(lab)
    r = tables.project_repos
    sql(
        lab.db,
        insert(r).values(
            project_id=project_id, name="lumen-app", origin=f"https://github.com/{REPO}.git", default_branch="main"
        ),
    )
    return project_id


def cursor_of(lab, project_id: int):
    c = tables.finding_fix_reads
    return sql(lab.db, select(c.c.read_until).where(c.c.project_id == project_id, c.c.repo == REPO))[0][0]


def read_listing(lab, monkeypatch, listed: list[dict], *, fail_page: int | None = None, reads: int = 3):
    monkeypatch.setattr(pulls, "with_token", FakeGitHub([], {}).with_token)
    monkeypatch.setattr(pulls, "pull_commits", FakeGitHub([], {}).pull_commits)

    async def api(app, token, method, path, doing, params):
        if params["page"] == fail_page:
            raise GitHubUnavailable("GitHub did not answer")
        page = listed[(params["page"] - 1) * pulls.PAGE : params["page"] * pulls.PAGE]
        return SimpleNamespace(status_code=200, json=lambda: page)

    monkeypatch.setattr(pulls, "_api", api)

    async def main():
        engine = create_async_engine(
            "postgresql+psycopg://",
            poolclass=NullPool,
            async_creator=lambda: psycopg.AsyncConnection.connect(lab.db.dsn),
        )
        try:
            return [await finding_fixes.read_fixes(engine, object()) for _ in range(reads)]
        finally:
            await engine.dispose()

    return asyncio.run(main())


@pytest.mark.parametrize(
    ("count", "capped"), [(0, False), (350, False), (4999, False), (5000, True), (5001, True)], ids=str
)
def test_a_repo_is_counted_read_in_full_or_over_the_page_cap_and_the_cursor_follows(lab, monkeypatch, count, capped):
    first_night(lab)
    project_id = watch_repo(lab)
    listed = [pull(number, "Busy repo", merged=False, state="open") for number in range(1000, 1000 + count)]
    first, second, third = read_listing(lab, monkeypatch, listed)
    assert first == outcome(cursor_initialised=1)
    expected = outcome(page_cap_hit=1) if capped else outcome(read_in_full=1)
    assert second == third == expected
    assert second["repos"] == (
        second["read_in_full"] + second["cursor_initialised"] + second["page_cap_hit"] + second["api_error"]
    )


def test_a_capped_read_leaves_the_cursor_and_a_full_read_moves_it(lab, monkeypatch):
    first_night(lab)
    project_id = watch_repo(lab)
    listed = [pull(number, "Busy repo", merged=False, state="open") for number in range(1000, 6001)]
    seeded = read_listing(lab, monkeypatch, listed, reads=1)
    start = cursor_of(lab, project_id)
    assert seeded == [outcome(cursor_initialised=1)]
    assert read_listing(lab, monkeypatch, listed, reads=2) == [outcome(page_cap_hit=1)] * 2
    assert cursor_of(lab, project_id) == start
    assert read_listing(lab, monkeypatch, [], reads=1) == [outcome(read_in_full=1)]
    assert cursor_of(lab, project_id) > start


def test_pull_requests_updated_at_the_same_instant_are_all_read_once(lab, monkeypatch):
    left = first_night(lab)["left"]
    project_id = watch_repo(lab)
    same = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    listed = [{**pull(number, "Same", merged=False, state="open"), "updated_at": same} for number in range(1000, 1250)]
    listed.append({**pull(1250, "Fix", body=f"Fixes Curator finding #{left['id']}"), "updated_at": same})
    first, second, third = read_listing(lab, monkeypatch, listed)
    assert (first, second) == (outcome(cursor_initialised=1), outcome(recorded=1, read_in_full=1))
    assert third == outcome(read_in_full=1)
    x = tables.finding_fixes
    assert sql(lab.db, select(x.c.finding_id, x.c.number)) == [(left["id"], 1250)]


def test_an_error_in_the_middle_of_a_read_counts_once_records_nothing_and_keeps_the_cursor(lab, monkeypatch):
    left = first_night(lab)["left"]
    project_id = watch_repo(lab)
    listed = [pull(number, "Busy repo", merged=False, state="open") for number in range(1000, 1150)]
    listed.insert(0, pull(999, "Fix", body=f"Fixes Curator finding #{left['id']}"))
    read_listing(lab, monkeypatch, listed, reads=1)
    start = cursor_of(lab, project_id)
    assert read_listing(lab, monkeypatch, listed, fail_page=2, reads=2) == [outcome(api_error=1)] * 2
    assert cursor_of(lab, project_id) == start
    x = tables.finding_fixes
    assert sql(lab.db, select(x.c.id)) == []
    assert read_listing(lab, monkeypatch, listed, reads=2) == [
        outcome(recorded=1, read_in_full=1),
        outcome(read_in_full=1),
    ]
    assert sql(lab.db, select(x.c.number)) == [(999,)]
