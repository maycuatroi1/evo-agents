from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy", reason="the hub's graph health needs the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub.curator import ledger, review
from evo_agents.hub.kg.eval import coverage as kg_coverage
from evo_agents.hub.kg.eval import health as kg_health_eval
from evo_agents.hub.kg.serve.files import Held
from evo_agents.hub.kg.serve.graph import BuiltGraph
from evo_agents.hub.server.kg.routes import health as kg_health
from evo_agents.kg import health as graph_health
from evo_agents.kg.graph import rows as graph_rows
from evo_agents.kg.health import is_test_path
from evo_agents.kg.review import ONTOLOGY_RULES, RULES
from evo_agents.kg.snapshot.core import Snapshot
from evo_agents.schema.policy import Label
from tests.kg import built
from tests.kg.hub_graph import hub_session
from tests.kg.projects import commit, git, make_project, write
from tests.kg.test_clusters import needs_engine

LENS_RULES = (*(rule for rule in RULES if rule not in ONTOLOGY_RULES), "ontology")

SHA = "4f1c2e7a9b3d5f60718293a4b5c6d7e8f9012345"
NOW = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)


def test_a_builds_coverage_keeps_the_mentions_of_each_source_the_commit_read_and_the_call_reach():
    coverage = {
        "sources": [
            {
                "id": "app",
                "items": 10,
                "mentions": 20,
                "resolved": 15,
                "ambiguous": 3,
                "dangling": 2,
                "samples": {"dangling": ["x.py"]},
                "read": {"commit": SHA, "ref": "origin/main", "base": "origin/main", "behind": 2, "url": "https://x"},
            },
            {"id": "docs", "items": 2, "mentions": 0},
            "not a source",
        ],
        "dangling_edges": 4,
        "warnings": ["ignored"],
    }
    reach = {"functions": 4, "uncalled_functions": 1, "uncalled_function_ratio": 0.25}
    assert graph_health.build_coverage(coverage, reach, skipped=True) == {
        "sources": [
            {
                "id": "app",
                "items": 10,
                "mentions": 20,
                "resolved": 15,
                "ambiguous": 3,
                "dangling": 2,
                "resolved_ratio": 0.75,
                "ambiguous_ratio": 0.15,
                "dangling_ratio": 0.1,
                "read": {"commit": SHA, "ref": "origin/main", "base": "origin/main", "behind": 2},
            },
            {
                "id": "docs",
                "items": 2,
                "mentions": 0,
                "resolved": 0,
                "ambiguous": 0,
                "dangling": 0,
                "resolved_ratio": 0.0,
                "ambiguous_ratio": 0.0,
                "dangling_ratio": 0.0,
            },
        ],
        "mentions": 20,
        "resolved": 15,
        "ambiguous": 3,
        "dangling": 2,
        "resolved_ratio": 0.75,
        "ambiguous_ratio": 0.15,
        "dangling_ratio": 0.1,
        "dangling_edges": 4,
        "python": reach,
        "skipped": True,
    }
    assert graph_health.build_coverage(None, None, skipped=False)["sources"] == []


@pytest.mark.parametrize(
    "path, test",
    [
        ("tests/hub/test_kg.py", True),
        ("evo_agents/tests/helpers.py", True),
        ("test_x.py", True),
        ("pkg/x_test.py", True),
        ("conftest.py", True),
        ("evo_agents/hub/testing.py", False),
        ("evo_agents/kg/store.py", False),
    ],
)
def test_a_test_path_is_one_of_tests(path, test):
    assert is_test_path(path) is test


@pytest.fixture
def demo(tmp_path, monkeypatch):
    monkeypatch.setenv("EVO_KG_HOME", str(tmp_path / "home"))
    project = make_project(tmp_path, tmp_path / "home")
    report = built.sync_build(project)
    return SimpleNamespace(project=project, report=report, app=tmp_path / "demo-app")


def test_a_built_graph_says_which_python_methods_no_call_reaches_and_which_files_each_git_source_holds(demo):
    report = demo.report
    reach = graph_rows.call_reach(built.rows_of(demo.project))
    assert reach == {
        "functions": 2,
        "uncalled_functions": 0,
        "uncalled_function_ratio": 0.0,
        "methods": 1,
        "uncalled_methods": 1,
        "uncalled_method_ratio": 1.0,
    }
    head = git(demo.app, "rev-parse", "HEAD").strip()
    tree = dict((line.split("\t")[1], line.split()[2]) for line in git(demo.app, "ls-tree", "-r", "HEAD").splitlines())
    assert graph_health.source_files(demo.project) == {"app": {"commit": head, "files": tree, "truncated": False}}
    kept = graph_health.build_coverage(report.coverage, reach, skipped=report.skipped)
    app = next(source for source in kept["sources"] if source["id"] == "app")
    assert app["read"]["commit"] == head and app["items"] >= len(tree) and kept["python"] == reach
    assert kept["resolved_ratio"] == graph_health.ratio(kept["resolved"], kept["mentions"])


def test_a_git_source_of_more_files_than_a_build_keeps_says_its_list_is_cut(demo, monkeypatch):
    monkeypatch.setattr(graph_health, "MAX_FILES", 2)
    found = graph_health.source_files(demo.project)["app"]
    assert found["truncated"] is True and list(found["files"]) == ["app/__init__.py", "app/search.py"]


def test_files_compare_with_the_default_branch_as_the_source_reads_its_tree():
    tree = {
        "app/a.py": "a1",
        "app/b.py": "b2",
        "app/new.py": "n1",
        "logo.png": "p1",
        "node_modules/x.js": "x1",
        ".claude/CLAUDE.md": "c1",
        "fixtures/big.json": "f1",
    }
    held = {"app/a.py": "a1", "app/b.py": "b1", "app/gone.py": "g1", ".claude/CLAUDE.md": "c1"}
    source = {"id": "app", "exclude": ["fixtures/*"], "allow": [".claude/CLAUDE.md"]}
    assert graph_health.compare_files(source, tree, held) == {
        "tree_files": 5,
        "graph_files": 4,
        "missing": 2,
        "stale": 1,
        "deleted": 1,
        "samples": {"missing": ["app/new.py", "logo.png"], "stale": ["app/b.py"], "deleted": ["app/gone.py"]},
    }
    selected_only = graph_health.compare_files({**source, "assets": False}, tree, held)
    assert selected_only["tree_files"] == 4 and selected_only["samples"]["missing"] == ["app/new.py"]
    samples = selected_only["samples"]
    assert graph_health.file_evidence("evo-agents", samples) == [
        "code:evo-agents:app/new.py",
        "code:evo-agents:app/b.py",
        "code:evo-agents:app/gone.py",
    ]
    assert graph_health.file_evidence(None, samples) == []


def test_the_lag_of_a_graph_is_the_age_of_the_oldest_commit_it_has_not_read():
    assert kg_coverage.lag_hours("2026-10-18T12:00:00Z", NOW) == 24.0
    assert kg_coverage.lag_hours("2026-10-19T11:30:00+00:00", NOW) == 0.5
    assert kg_coverage.lag_hours("2026-10-20T00:00:00Z", NOW) == 0.0
    assert kg_coverage.lag_hours(None, NOW) is None and kg_coverage.lag_hours("yesterday", NOW) is None
    assert kg_coverage.lag_hours("2026-10-18T12:00:00", NOW) is None


def kg_body(**numbers) -> dict:
    tools = numbers.pop("tools", [{"tool": "kg_search", "calls": numbers.get("calls", 0), "empty": 0}])
    return {"calls": 0, "empty": 0, "searches": 0, "fallbacks": 0, "edited": 0, "in_results": 0, "in_top": 0} | {
        "tools": tools,
        **numbers,
    }


def test_retrieval_adds_up_what_the_facets_say_of_the_graphs_lookups():
    bodies = [
        (
            "session:a",
            kg_body(
                calls=4,
                empty=2,
                searches=3,
                fallbacks=1,
                edited=2,
                in_results=2,
                in_top=1,
                lookup_tokens=[100, 300, 50, 900],
                answer={"lookups": 2, "tokens": 400},
                chains=2,
                grep_after=1,
                queries=2,
                clicked=1,
                click_ranks={"1": 1},
            ),
        ),
        (
            "run:7:1",
            kg_body(
                calls=3,
                empty=1,
                fallbacks=1,
                edited=1,
                tools=[{"tool": "kg_search", "calls": 2}, {"tool": "kg_status", "calls": 1}],
            ),
        ),
        (
            "session:b",
            kg_body(
                calls=2,
                edited=1,
                in_results=1,
                in_top=1,
                lookup_tokens=[200, 20],
                answer={"lookups": 1, "tokens": 200},
                chains=1,
                queries=1,
                clicked=1,
                click_ranks={"3": 1, "x": 4},
            ),
        ),
        ("session:c", None),
        ("session:d", kg_body()),
    ]
    assert kg_coverage.retrieval(bodies) == {
        "used": 3,
        "calls": 9,
        "lookups": 8,
        "empty": 3,
        "searches": 3,
        "fallbacks": 2,
        "edited": 4,
        "in_results": 3,
        "in_top": 2,
        "empty_rate": 0.375,
        "fallback_rate": 0.6667,
        "in_top_rate": 0.5,
        "misses": 2,
        "evidence": ["session:a", "run:7:1"],
        "tokens_per_lookup": {"p50": 100, "p90": 900},
        "answered": 2,
        "tokens_to_answer": {"p50": 200, "p90": 400},
        "lookups_to_answer": {"p50": 1, "p90": 2},
        "chains": 3,
        "grep_after": 1,
        "queries": 3,
        "clicked": 2,
        "chains_uncovered": 0,
        "chains_covered": 0,
        "grep_after_uncovered": 0,
        "grep_after_covered": 0,
        "grep_after_rate": 0.3333,
        "grep_after_uncovered_rate": 0.0,
        "grep_after_covered_rate": 0.0,
        "click_rate": 0.6667,
        "click_ranks": {"1": 1, "3": 1},
    }, "a facet before version 3 counts none of the labels' figures"
    nothing = kg_coverage.retrieval([])
    assert (
        nothing["used"] == 0 and nothing["empty_rate"] == 0.0 and nothing["tokens_per_lookup"] == {"p50": 0, "p90": 0}
    )
    assert kg_coverage.percentile([5], 0.9) == 5 and kg_coverage.percentile([1, 2, 3, 4], 0.5) == 2


def health_figures(
    behind: int, missing: int, empty: int, fallbacks: int, edited: int, in_top: int, grep_after_rate: float = 0.25
) -> dict:
    return {
        "sources": [
            {"source": "app", "behind": behind, "missing": missing, "stale": 1, "deleted": 0, "evidence": ["code:a:x"]},
            {"source": "kb", "behind": None, "missing": None, "why": "the hub reads the default branches on GitHub"},
        ],
        "retrieval": {
            "empty": empty,
            "fallbacks": fallbacks,
            "edited": edited,
            "in_top": in_top,
            "misses": edited - in_top,
            "tokens_per_lookup": {"p50": 400, "p90": 2000},
            "tokens_to_answer": {"p50": 1200, "p90": 5000},
            "chains": 8,
            "grep_after_rate": grep_after_rate,
            "queries": 4,
            "click_rate": 0.5,
        },
    }


def night(activity: int, **health) -> dict:
    return {"sessions": {"digests": activity}, "runs": {"done": 0}, "kg_health": health_figures(**health)}


def test_the_lens_kg_health_has_its_figure_and_metrics_in_the_ledger():
    assert (
        list(review.LENSES)[-4:] == ["kg_health", "kg_init", "kg_questions", "kg_entity_map"]
        and "kg_health" in review.FIGURE_KEYS
    )
    queue = tuple(f"kg_review_{rule}" for rule in LENS_RULES)
    assert ledger.LENS_METRICS["kg_health"] == (
        "kg_behind",
        "kg_files_off",
        "kg_empty",
        "kg_fallbacks",
        "kg_misses",
        "kg_lookup_tokens_p50",
        "kg_lookup_tokens_p90",
        "kg_answer_tokens",
        "kg_grep_after",
        "kg_unclicked",
        *queue,
    )
    before = night(4, behind=3, missing=2, empty=4, fallbacks=2, edited=4, in_top=1)
    values = [ledger.read_metric(before, key) for key in ledger.LENS_METRICS["kg_health"]]
    assert values == [
        3.0,
        3.0,
        4.0,
        2.0,
        3.0,
        400.0,
        2000.0,
        1200.0,
        25.0,
        50.0,
        *[0.0] * len(LENS_RULES),
    ]
    assert len(ledger.LENS_METRICS["kg_health"]) <= ledger.MAX_METRICS, "a trigger holds every metric of the lens"
    before["kg_health"]["review"] = {"build_id": 7, "open": {"dangling_mention": 2, "bulk_noise": 1}}
    assert ledger.read_metric(before, "kg_review_dangling_mention") == 2.0
    assert ledger.read_metric(before, "kg_review_bulk_noise") == 1.0
    assert ledger.read_metric(before, "kg_review_possible_duplicate") == 0.0
    assert ledger.metric_words("kg_review_unmentioned_document").startswith("open review items: documents")
    assert ledger.read_metric({}, "kg_behind") == 0.0 and ledger.read_metric({"kg_health": None}, "kg_misses") == 0.0
    trigger = ledger.trigger_of(before, "kg_health", ["code:a:x"], night="2026-10-18")
    assert [item["key"] for item in trigger["metrics"]] == list(ledger.LENS_METRICS["kg_health"])
    assert trigger["metrics"][0]["what"] == "commits of the default branches the knowledge graph has not read"
    seen = set()
    for offset in range(len(review.LENSES)):
        seen |= set(review.lenses_for(date(2026, 10, 8) + timedelta(days=offset)))
    assert "kg_health" in seen
    prompt = review.build_review_prompt("demo", date(2026, 10, 8), ["kg_health"], [], before)
    assert "- kg_health: the knowledge graph's health" in prompt and '"kg_health"' in prompt


def test_a_level_of_the_graph_compares_as_it_is_and_a_count_per_session_or_run():
    before = night(4, behind=3, missing=2, empty=4, fallbacks=2, edited=4, in_top=1)
    trigger = ledger.trigger_of(before, "kg_health", [])
    busier = night(8, behind=3, missing=2, empty=4, fallbacks=2, edited=4, in_top=1)
    outcome = ledger.outcome_of(trigger, busier)
    changes = {item["key"]: item["change"] for item in outcome["metrics"]}
    assert changes == {
        "kg_behind": "same",
        "kg_files_off": "same",
        "kg_empty": "better",
        "kg_fallbacks": "better",
        "kg_misses": "better",
        "kg_lookup_tokens_p50": "same",
        "kg_lookup_tokens_p90": "same",
        "kg_answer_tokens": "same",
        "kg_grep_after": "same",
        "kg_unclicked": "same",
        **{f"kg_review_{rule}": "same" for rule in LENS_RULES},
    }
    assert outcome["result"] == "keep"
    grepping = night(4, behind=3, missing=2, empty=4, fallbacks=2, edited=4, in_top=1, grep_after_rate=0.75)
    changes = {item["key"]: item["change"] for item in ledger.outcome_of(trigger, grepping)["metrics"]}
    assert changes["kg_grep_after"] == "worse", "three times the chains a grep followed"
    lagging = night(4, behind=9, missing=8, empty=4, fallbacks=2, edited=4, in_top=1)
    worse = ledger.outcome_of(trigger, lagging)
    assert worse["result"] == "revert" and "commits of the default branches" in worse["reason"]
    assert ledger.worse_evidence(lagging, worse) == ["code:a:x"]
    emptier = night(4, behind=3, missing=2, empty=9, fallbacks=6, edited=4, in_top=1)
    emptier["kg_health"]["retrieval"]["evidence"] = ["session:s1", "run:4:1"]
    assert ledger.worse_evidence(emptier, ledger.outcome_of(trigger, emptier)) == ["session:s1", "run:4:1"]


def test_open_review_items_are_a_level_of_the_graph_with_no_evidence_of_their_own():
    before = night(4, behind=3, missing=2, empty=4, fallbacks=2, edited=4, in_top=1)
    before["kg_health"]["review"] = {"build_id": 7, "open": {"possible_duplicate": 2}}
    trigger = ledger.trigger_of(before, "kg_health", ["code:a:x"])
    after = night(4, behind=3, missing=2, empty=4, fallbacks=2, edited=4, in_top=1)
    after["kg_health"]["review"] = {"build_id": 8, "open": {"possible_duplicate": 9}}
    after["kg_health"]["sources"][0]["evidence"] = ["code:app:lagging.py"]
    outcome = ledger.outcome_of(trigger, after)
    changes = {item["key"]: item["change"] for item in outcome["metrics"]}
    assert changes["kg_review_possible_duplicate"] == "worse"
    assert changes["kg_behind"] == "same" and changes["kg_review_bulk_noise"] == "same"
    assert outcome["result"] == "revert"
    assert "kg_review_possible_duplicate" in ledger.LEVEL_METRICS
    assert ledger.worse_evidence(after, outcome) == []


def plan(sha: str, **step) -> dict:
    done = {"id": 1, "title": "Ranking of search results", "repo": "app", "status": "done", "evidence": f"app@{sha}"}
    return {"id": "demo", "goal": "Search.", "repos": [{"repo": "app"}], "steps": [done | step]}


def test_the_eval_asks_the_done_steps_whose_commits_the_graph_read(demo):
    head = git(demo.app, "rev-parse", "HEAD").strip()
    commits = kg_health_eval.GraphCommits(built.view_of(demo.project))
    assert commits.changed(head[:10], "app")[1] == 5 and commits.changed(head, "other") is None
    bodies = [
        ("demo", plan(head[:10])),
        ("pending", plan(head, status="pending")),
        ("unread", plan("a1b2c3d4e5")),
        ("no-repo", {"id": "no-repo", "repos": [], "steps": [{"id": 2, "status": "done", "evidence": head}]}),
    ]
    questions, skipped, available, sources = kg_health_eval.plan_questions("demo", bodies, commits)
    assert available == 1 and [q.id for q in questions] == ["demo#1"] and sources == {"commits": 1}
    assert questions[0].files == tuple(
        ("app", path) for path in sorted(graph_health.source_files(demo.project)["app"]["files"])
    )
    assert [str(s) for s in skipped] == [
        "unread#1: none of its 1 commit(s) is in the graph of app, and no pull request or path of its evidence "
        "gives a file",
        "no-repo#2: no repo named",
    ]
    session = hub_session(demo.project, "agent")
    scored = kg_health_eval.score(questions, skipped, available, session, sources=sources)
    left_out = kg_health_eval.plan_questions("demo", bodies, commits, leave_out={"demo#1"})
    assert left_out[0] == [] and left_out[2] == 0
    assert scored["types"] == ["plan-step"] and scored["questions"] == 1 and scored["plan_steps"] == 1
    assert scored["skipped"] == 2 and scored["skipped_by"] == {"no_repo": 1, "not_in_graph": 1}
    assert scored["dropped"] == round(2 / 3, 4) and scored["answers_from"] == {"commits": 1}
    row = scored["methods"]["kg_search"]
    assert row["n"] == 1 and 0.0 <= row["recall@5"] <= 1.0 and row["errors"] == 0
    assert row["hit@5"] in (0.0, 1.0) and row["capped_recall@5"] >= row["recall@5"]
    assert scored["by_type"]["plan-step"]["kg_search"] == row
    assert scored["digest"] == kg_health_eval.questions_digest(questions)
    empty = kg_health_eval.score([], [], 0, None)
    assert empty["methods"] == {} and empty["by_type"] == {} and empty["dropped"] == 0.0


def stored(demo, qid: str, text: str, *files: tuple[str, str]):
    return kg_health_eval.Question(qid, text, "where", "demo", "app", files)


def test_a_stored_question_whose_answer_files_left_the_graph_is_skipped_as_stale(demo):
    commits = kg_health_eval.GraphCommits(built.view_of(demo.project))
    live = sorted(graph_health.source_files(demo.project)["app"]["files"])[0]
    gone = stored(demo, "gone", "where is it", ("app", "removed/old.py"), ("app", "removed/older.py"))
    kept, skipped = kg_health_eval.drop_stale([gone, stored(demo, "live", "where", ("app", live))], commits, "demo")
    assert [q.id for q in kept] == ["live"]
    assert [(s.step, s.reason, s.type) for s in skipped] == [("gone", "stale_answers", "where")]
    scored = kg_health_eval.score(kept, skipped, 0, hub_session(demo.project, "agent"))
    assert scored["skipped_by"] == {"stale_answers": 1} and scored["skipped_by_type"] == {"where": {"stale_answers": 1}}
    assert scored["questions"] == 1 and scored["dropped"] == 0.0, "a stale stored question is no dropped plan step"


def test_a_stored_question_with_some_answer_files_gone_is_scored_on_those_that_remain(demo):
    commits = kg_health_eval.GraphCommits(built.view_of(demo.project))
    live = sorted(graph_health.source_files(demo.project)["app"]["files"])[0]
    mixed = stored(demo, "mixed", Path(live).stem, ("app", live), ("app", "removed/old.py"))
    kept, skipped = kg_health_eval.drop_stale([mixed], commits, "demo")
    assert skipped == [] and kept[0].files == (("app", live),)
    row = kg_health_eval.score(kept, skipped, 0, hub_session(demo.project, "agent"))["methods"]["kg_search"]
    assert row["n"] == 1 and row["hit@5"] == 1.0, "the live file ranks within 5 and the gone one costs no recall"


def test_a_step_whose_commits_change_more_than_twenty_files_is_still_asked(demo):
    for index in range(21):
        write(demo.app / f"many/f{index}.py", f"X = {index}\n")
    commit(demo.app, "many files")
    built.sync_build(demo.project)
    head = git(demo.app, "rev-parse", "HEAD").strip()
    commits = kg_health_eval.GraphCommits(built.view_of(demo.project))
    questions, skipped, available, _ = kg_health_eval.plan_questions("demo", [("demo", plan(head))], commits)
    scored = kg_health_eval.score(questions, skipped, available, hub_session(demo.project, "agent"))
    assert available == 1 and skipped == [] and len(questions[0].files) == 21
    row = scored["methods"]["kg_search"]
    assert row["recall@5"] <= 5 / 21 and row["capped_recall@5"] >= row["recall@5"]


class FakeGraph:
    def __init__(self, nodes: list[dict], changes: dict[str, list[str]]):
        self.by_id = {node["id"]: node for node in nodes}
        self.changes = changes

    def alive_ids(self, table):
        return list(self.by_id)

    def nodes(self, ids):
        return {i: self.by_id[i] for i in ids if i in self.by_id}

    def edges_of(self, node, *, direction="both", limit=200):
        return [{"rel": "changes", "dst": f"app:file:{path}"} for path in self.changes.get(node, [])][:limit]


SQUASHED = "9" * 40
MERGED = "8a" * 20


def squashed_graph() -> FakeGraph:
    files = [{"id": f"app:file:{p}", "kind": "File"} for p in ("src/rank.py", "src/search.py", "README.md")]
    nodes = files + [
        {"id": "app:commit:" + MERGED, "kind": "Commit", "props": {"sha": MERGED, "repo": "app", "files": 2}},
        {
            "id": "app-git:pr:12",
            "kind": "PullRequest",
            "props": {"repo": "app", "number": 12, "head": "feat/rank", "status": "merged", "merge_commit": MERGED},
        },
    ]
    return FakeGraph(nodes, {"app:commit:" + MERGED: ["src/rank.py", "src/search.py"]})


def test_a_squashed_steps_answers_come_from_its_pull_request_or_the_paths_of_its_evidence():
    commits = kg_health_eval.GraphCommits(squashed_graph())
    bodies = [
        ("by-branch", plan(SQUASHED[:10], evidence=f"app@{SQUASHED[:10]} on feat/rank")),
        ("by-number", plan(SQUASHED[:10], evidence=f"app@{SQUASHED[:10]}, merged in PR #12")),
        ("by-paths", plan(SQUASHED[:10], evidence=f"app@{SQUASHED[:10]}: edited src/rank.py and app:README.md")),
        ("lost", plan(SQUASHED[:10], evidence=f"app@{SQUASHED[:10]} on feat/other, edited gone.py")),
    ]
    questions, skipped, available, sources = kg_health_eval.plan_questions("demo", bodies, commits)
    found = {q.id: q.files for q in questions}
    assert found["by-branch#1"] == found["by-number#1"] == (("app", "src/rank.py"), ("app", "src/search.py"))
    assert found["by-paths#1"] == (("app", "src/rank.py"), ("app", "README.md"))
    assert sources == {"pull_requests": 2, "evidence_paths": 1} and available == 3
    assert [(s.step, s.reason) for s in skipped] == [("lost#1", "not_in_graph")]
    assert kg_health_eval.evidence_branch("evo-agents@86df203 on feat/kg-retrieval-quality.") == (
        "feat/kg-retrieval-quality"
    )
    assert kg_health_eval.evidence_pulls("see pull/7, PR 9 and #12; plan#3 is a step") == [7, 9, 12]


def test_drop_stale_keeps_a_question_answered_in_a_source_whose_id_is_not_its_repo():
    notes = [
        {"id": f"notes:file:{p}", "kind": "File", "props": {"repo": "notes-harness", "path": p}}
        for p in ("plans/a.yaml", "docs/b.md")
    ]
    commits = kg_health_eval.GraphCommits(FakeGraph([*squashed_graph().by_id.values(), *notes], {}))
    harness = kg_health_eval.Question("h", "where", "where", "demo", "app", (("notes-harness", "docs/b.md"),))
    mixed = kg_health_eval.Question(
        "m", "where", "where", "demo", "app", (("notes-harness", "plans/a.yaml"), (None, "src/rank.py"))
    )
    gone = kg_health_eval.Question("g", "where", "where", "demo", "app", (("notes-harness", "docs/gone.md"),))
    kept, skipped = kg_health_eval.drop_stale([harness, mixed, gone], commits, "demo")
    assert [(q.id, q.files) for q in kept] == [("h", harness.files), ("m", mixed.files)]
    assert [(s.step, s.reason) for s in skipped] == [("g", "stale_answers")]
    assert commits.files("notes", ["docs/b.md"]) == ["docs/b.md"] and commits.files("app", ["docs/b.md"]) == []


def test_the_eval_asks_the_holdout_part_of_the_set_of_its_project_and_scores_each_type():
    from evo_agents.kg.eval.core import HOLDOUT, Question, QuestionSet, split_of

    ids = [f"q{n}" for n in range(40)]
    holdout_ids = [i for i in ids if split_of(i) == HOLDOUT]
    assert holdout_ids and len(holdout_ids) < len(ids)
    asked = [Question(i, "rank search", "where", None, "app", (("app", "src/rank.py"),)) for i in ids]
    other = Question("elsewhere", "x", "where", "other", "app", (("app", "x.py"),))
    question_set = QuestionSet([*asked, other], "demo", 2)
    holdout = kg_health_eval.holdout_questions(question_set, "demo")
    assert [q.id for q in holdout] == holdout_ids

    class OneHit:
        def call(self, tool, params):
            nodes = [{"id": "app:file:src/rank.py", "kind": "File", "props": {"path": "src/rank.py", "repo": "app"}}]
            return {"structuredContent": {"results": nodes}, "content": [{"type": "text", "text": "src/rank.py"}]}

    step = Question("demo#1", "rank", "plan-step", "demo", "app", (("app", "src/a.py"), ("app", "src/rank.py")))
    about = {"name": "demo", "version": 2, "digest": "d", "holdout": len(holdout)}
    scored = kg_health_eval.score(
        [*holdout, step], [], 1, OneHit(), plan_steps=1, question_set=about, sink=kg_health_eval.AGENT_SINK
    )
    assert scored["types"] == ["plan-step", "where"] and scored["set"] == about
    assert scored["sink"] == "claude-code@anthropic" and scored["plan_steps"] == 1
    assert scored["by_type"]["where"]["kg_search"]["hit@5"] == 1.0
    assert scored["by_type"]["plan-step"]["kg_search"]["recall@5"] == 0.5
    assert scored["methods"]["kg_search"]["n"] == len(holdout) + 1
    assert kg_health_eval.hit_percent(scored) == 100.0
    assert kg_health_eval.tokens_per_file(scored) == scored["methods"]["kg_search"]["tokens_per_file"] > 0
    assert scored["holdout"] is None

    held = kg_health_eval.score(
        [*holdout, step], [], 1, OneHit(), plan_steps=1, question_set=about, holdout=[q.id for q in holdout]
    )
    assert held["holdout"]["kg_search"]["n"] == len(holdout) and held["holdout"]["kg_search"]["recall@5"] == 1.0
    assert held["methods"]["kg_search"]["recall@5"] < 1.0
    assert kg_health_eval.tokens_per_file(held) == held["holdout"]["kg_search"]["tokens_per_file"]
    assert kg_health_eval.tokens_per_file(held) < held["methods"]["kg_search"]["tokens_per_file"]


class FileBlobs:
    def __init__(self, path: Path):
        self.data = path.read_bytes()
        self.sha256 = hashlib.sha256(self.data).hexdigest()
        self.fetched = 0

    def fetch(self, key, handle, limit):
        self.fetched += 1
        handle.write(self.data)
        return self.sha256, len(self.data)


def test_the_eval_reads_the_hubs_artifact_as_the_owner_through_the_hub_sink_and_keeps_a_score_it_had(
    demo, tmp_path, monkeypatch
):
    staged = artifact(demo, tmp_path)
    blobs = FileBlobs(staged)
    graph = BuiltGraph(7, blobs.sha256, len(blobs.data), demo.report.content_hash, 1, 1, NOW)
    level = demo.project.policy.levels.index("internal")
    access = SimpleNamespace(
        max_level="internal",
        rules=SimpleNamespace(
            policy=demo.project.policy,
            ceiling=lambda max_level, sink, audience=frozenset(): Label(level, 0, "U", audience),
        ),
    )
    head = git(demo.app, "rev-parse", "HEAD").strip()
    loaded = held(demo, 7)
    plans = [("demo", plan(head))]
    first = kg_health._evaluate("demo", access, "agent", [graph], plans, None, loaded=loaded)
    assert first["sink"] == "agent" and first["set"] is None
    assert first["build_id"] == 7 and first["content_hash"] == graph.content_hash and first["questions"] == 1
    assert first["methods"]["kg_search"]["n"] == 1 and blobs.fetched == 0

    def no_score(*args):
        raise AssertionError("the same questions of the same graph are not asked again")

    monkeypatch.setattr(kg_health_eval, "score", no_score)
    again = kg_health._evaluate("demo", access, "agent", [graph], plans, first, loaded=loaded)
    assert again == first
    assert first["audience"] == kg_health.audience_digest(frozenset())

    monkeypatch.undo()
    heard = frozenset({"chat:7"})
    read = kg_health._evaluate("demo", access, "agent", [graph], plans, first, None, heard, loaded)
    assert read["audience"] == kg_health.audience_digest(heard) != first["audience"]


def test_the_optimize_measure_sets_aside_tune_questions_whose_answer_files_left_the_graph(demo):
    from evo_agents.hub.server.kg.service import optimize
    from evo_agents.kg.eval.core import HOLDOUT, TUNE, Question, QuestionSet, split_of

    live = sorted(graph_health.source_files(demo.project)["app"]["files"])[0]
    ids = [f"q{n}" for n in range(60)]
    tune_ids = [i for i in ids if split_of(i) == TUNE]
    holdout_id = next(i for i in ids if split_of(i) == HOLDOUT)
    stale_id, live_id = tune_ids[:2]
    questions = [
        Question(stale_id, "where is it", "where", None, "app", (("app", "removed/old.py"),)),
        Question(live_id, Path(live).stem, "where", None, "app", (("app", live),)),
        Question(holdout_id, Path(live).stem, "where", None, "app", (("app", live),)),
    ]
    graph = BuiltGraph(7, "sha", 1, demo.report.content_hash, 1, 1, NOW)
    level = demo.project.policy.levels.index("internal")
    access = SimpleNamespace(
        max_level="internal",
        rules=SimpleNamespace(
            policy=demo.project.policy,
            ceiling=lambda max_level, sink, audience=frozenset(): Label(level, 0, "U", audience),
        ),
    )
    found = optimize._measure_graph(
        "demo", access, "agent", [graph], (QuestionSet(questions, "demo", 1), "d"), 1.0, True, loaded=held(demo, 7)
    )
    assert {row["n"] for row in found["tuned"].values()} == {1}


def test_the_optimize_measure_by_meaning_records_the_embed_and_vector_scans_per_call(demo, monkeypatch):
    from evo_agents.hub.server.kg.service import optimize
    from evo_agents.kg import call_timing
    from evo_agents.kg.eval.core import HOLDOUT, Question, QuestionSet, split_of
    from evo_agents.kg.rank import semantic
    from evo_agents.kg.snapshot.core import SnapshotView

    live = sorted(graph_health.source_files(demo.project)["app"]["files"])[0]
    holdout_id = next(i for i in (f"q{n}" for n in range(60)) if split_of(i) == HOLDOUT)
    questions = [Question(holdout_id, Path(live).stem, "where", None, "app", (("app", live),))]
    scored = []

    def score(asked, skipped, available, session, **kw):
        scored.append(session.semantic)
        if session.semantic:
            for _ in range(3):
                with call_timing.phase("embed"):
                    pass
                with call_timing.phase("vectors"):
                    pass
        row = {"n": 1, "hit@5": 1.0, "tokens_per_hit": 10.0, "tokens_per_file": 10.0, "p95_ms": 5.0}
        assert (kw.get("slow_ms") is not None) == session.semantic
        return {"methods": {"kg_search": row}}

    monkeypatch.setattr(optimize.kg_health_eval, "score", score)
    monkeypatch.setattr(SnapshotView, "vector_info", lambda self: SimpleNamespace(model="m"))
    monkeypatch.setattr(semantic, "embedder", lambda name: None)
    graph = BuiltGraph(7, "sha", 1, demo.report.content_hash, 1, 1, NOW)
    level = demo.project.policy.levels.index("internal")
    access = SimpleNamespace(
        max_level="internal",
        rules=SimpleNamespace(
            policy=demo.project.policy,
            ceiling=lambda max_level, sink, audience=frozenset(): Label(level, 0, "U", audience),
        ),
    )
    found = optimize._measure_graph(
        "demo", access, "agent", [graph], (QuestionSet(questions, "demo", 1), "d"), 1.0, False, loaded=held(demo, 7)
    )
    assert scored == [False, True]
    assert "spans" not in found["words"]
    spans = found["meaning"]["spans"]
    assert spans["questions"] == 1
    assert set(spans) == {"questions", "embed", "vectors"}
    for name in ("embed", "vectors"):
        assert spans[name]["calls"] == 3
        assert set(spans[name]) == {"calls", "total_ms", "p50_ms", "p95_ms"}
    assert call_timing.current() is None


def test_call_timing_spans_keep_each_call_only_when_asked():
    from evo_agents.kg import call_timing

    with call_timing.timing() as plain:
        plain.add("embed", 0.5)
    assert plain.spans("embed") == {}
    with call_timing.timing(samples=True) as kept:
        for seconds in (0.1, 0.2, 0.3, 0.4):
            kept.add("embed", seconds)
    assert kept.spans("embed", "vectors") == {
        "embed": {"calls": 4, "total_ms": 1000.0, "p50_ms": 200.0, "p95_ms": 400.0}
    }
    assert kept.ms(total=False)["embed"] == 1000.0


def artifact(demo, tmp_path: Path) -> Path:
    staged = tmp_path / "artifact.bin"
    staged.write_bytes(demo.report.content_hash.encode())
    return staged


class SnapshotFile:
    def __init__(self, snapshot: Snapshot):
        self.snapshot = snapshot
        self.content_hash = snapshot.content_hash

    def view(self, reader, ceiling, tuning):
        return self.snapshot.view(reader, ceiling, tuning)


def held(demo, build_id: int) -> Held:
    return Held(build_id, SnapshotFile(Snapshot.from_stored(built.rows_of(demo.project))))


@needs_engine
def test_the_review_counts_read_the_hubs_artifact_as_the_owner_and_leave_the_dismissed_aside(demo, tmp_path):
    staged = artifact(demo, tmp_path)
    stored = built.view_of(demo.project).review_items()
    assert stored, "the demo project's build has a review queue"
    blobs = FileBlobs(staged)
    graph = BuiltGraph(7, blobs.sha256, len(blobs.data), demo.report.content_hash, 1, 1, NOW)
    level = demo.project.policy.levels.index("internal")
    access = SimpleNamespace(
        max_level="internal",
        rules=SimpleNamespace(
            policy=demo.project.policy, ceiling=lambda max_level, sink: Label(level, 0, "U", frozenset())
        ),
    )
    loaded = held(demo, 7)
    found = kg_health._review("demo", access, "agent", [graph], set(), loaded)
    assert found["build_id"] == 7 and set(found["open"]) == set(RULES)
    assert 0 < sum(found["open"].values()) <= len(stored) == sum(demo.report.coverage["review"].values())
    one = stored[0]
    fewer = kg_health._review("demo", access, "agent", [graph], {one["fingerprint"]}, loaded)
    assert fewer["open"][one["rule"]] == found["open"][one["rule"]] - 1
    assert kg_coverage.review_open({"review": fewer}, one["rule"]) == fewer["open"][one["rule"]]


def test_the_health_command_prints_a_row_a_source_and_the_score():
    from evo_agents.hub.cli import kg as kg_cli

    source = {"source": "code", "commit": SHA, "behind": 2, "lag_hours": 6.5, "missing": 1, "stale": 0, "deleted": 3}
    assert kg_cli._source_row(source) == ("code", SHA[:12], "2", "6.5", "1", "0", "3", "")
    assert kg_cli._source_row({"source": "kb", "why": "off GitHub"}) == (
        "kb",
        "-",
        "-",
        "-",
        "-",
        "-",
        "-",
        "off GitHub",
    )
    row = {"hit@5": 0.5, "recall@5": 0.25, "mrr": 0.4, "empty": 0.0, "tokens_per_file": 800.0}
    scored = {"build_id": 7, "questions": 12, "skipped": 1, "methods": {"kg_search": row}}
    scored["set"] = {"name": "evo-agents", "version": 3, "holdout": 9}
    assert kg_cli._eval_line(scored) == (
        "retrieval eval of build 7: 12 questions (9 holdout of set evo-agents v3), 1 step(s) left out, kg_search "
        "hit@5 0.5, R@5 0.25, MRR 0.4, empty 0.0, tok/file 800.0"
    )
    assert kg_cli._eval_line({"why": "no graph yet"}) == "retrieval eval: no graph yet"
    assert kg_cli._eval_line(None) == "retrieval eval: no question"


def eval_found(**kwargs) -> dict:
    whole = {"hit@5": 0.6156, "recall@5": 0.5, "mrr": 0.4, "empty": 0.1, "tokens_per_file": 590.8}
    return {"build_id": 7, "questions": 398, "methods": {"kg_search": whole}, **kwargs}


def test_the_health_line_without_a_set_keeps_the_whole_figures_unlabelled():
    from evo_agents.hub.cli import kg as kg_cli

    line = kg_cli._eval_line(eval_found())
    assert line == (
        "retrieval eval of build 7: 398 questions, kg_search hit@5 0.6156, R@5 0.5, MRR 0.4, empty 0.1, tok/file 590.8"
    )
    zero = kg_cli._eval_line(eval_found(set={"name": "s", "version": 1, "holdout": 0, "holdout_asked": 0}))
    assert "whole set" not in zero and "missing" not in zero and "scored" not in zero


def test_the_health_line_labels_whole_set_and_holdout_figures_apart():
    from evo_agents.hub.cli import kg as kg_cli

    holdout = {"n": 98, "hit@5": 0.6327, "tokens_per_file": 470.1}
    found = eval_found(
        set={"name": "s", "version": 2, "holdout": 98, "holdout_asked": 100}, holdout={"kg_search": holdout}
    )
    line = kg_cli._eval_line(found)
    assert "kg_search whole set hit@5 0.6156" in line and "whole set tok/file 590.8" in line
    assert line.endswith("; holdout (98 scored of 100 asked) hit@5 0.6327 (fraction of questions), tok/file 470.1")


def test_a_holdout_asked_without_a_valid_row_prints_missing_and_never_the_whole_set_figures():
    from evo_agents.hub.cli import kg as kg_cli

    about = {"name": "s", "version": 2, "holdout": 0, "holdout_asked": 5}
    for held in (None, {}, {"kg_search": {}}, {"kg_search": {"n": 3, "hit@5": None, "tokens_per_file": 1.0}}):
        line = kg_cli._eval_line(eval_found(set=about, holdout=held))
        assert line.endswith("; holdout missing (5 asked, none scored)")
        assert line.count("590.8") == 1 and "0.6156" in line


def test_a_holdout_of_zero_hits_shows_zero_and_is_not_missing():
    from evo_agents.hub.cli import kg as kg_cli

    row = {"n": 4, "hit@5": 0.0, "tokens_per_file": 0}
    about = {"name": "s", "version": 2, "holdout": 4, "holdout_asked": 4}
    line = kg_cli._eval_line(eval_found(set=about, holdout={"kg_search": row}))
    assert line.endswith("; holdout (4 scored of 4 asked) hit@5 0.0 (fraction of questions), tok/file 0")
    assert "missing" not in line


def holdout_row(outcomes: list) -> dict:
    row = kg_health_eval.summarize(outcomes, kg_health_eval.ALL_TYPES, "kg_search")
    return {key: row.get(key) for key in kg_health_eval.SCORE_KEYS}


def missed(qid: str):
    from evo_agents.kg.eval.core import Outcome

    question = kg_health_eval.Question(qid, "where", "where", "demo", "app", (("app", "a.py"),))
    return Outcome(question, "kg_search", ranks=[None], count=3, tokens=10)


def test_a_scored_holdout_with_no_hit_shows_zero_and_a_null_cost_per_file():
    from evo_agents.hub.cli import kg as kg_cli

    row = holdout_row([missed(f"q{i}") for i in range(4)])
    assert (row["n"], row["hit@5"], row["tokens_per_file"]) == (4, 0.0, None)
    about = {"name": "s", "version": 2, "holdout": 4, "holdout_asked": 4}
    line = kg_cli._eval_line(eval_found(set=about, holdout={"kg_search": row}))
    assert line.endswith(
        "; holdout (4 scored of 4 asked) hit@5 0.0 (fraction of questions), tok/file not available (null)"
    )
    assert "missing" not in line and "none scored" not in line and line.count("590.8") == 1


def test_a_holdout_row_absent_or_of_zero_scored_prints_missing():
    from evo_agents.hub.cli import kg as kg_cli

    about = {"name": "s", "version": 2, "holdout": 0, "holdout_asked": 3}
    empty = holdout_row([])
    assert (empty["n"], empty["hit@5"], empty["tokens_per_file"]) == (0, 0.0, None)
    for held in (None, {"kg_search": empty}):
        line = kg_cli._eval_line(eval_found(set=about, holdout=held))
        assert line.endswith("; holdout missing (3 asked, none scored)")
        assert line.count("590.8") == 1 and "not available" not in line


def test_a_holdout_asked_with_no_method_row_prints_the_why_alone():
    from evo_agents.hub.cli import kg as kg_cli

    about = {"name": "s", "version": 2, "holdout": 4, "holdout_asked": 4}
    row = holdout_row([missed("q")])
    found = {"build_id": 7, "questions": 0, "methods": {}, "set": about, "holdout": {"kg_search": row}}
    assert kg_cli._eval_line(found) == "retrieval eval: no question"
    assert kg_cli._eval_line({**found, "why": "no graph"}) == "retrieval eval: no graph"


def moved_graph() -> kg_health_eval.GraphCommits:
    ids = [
        "app:file:evo_agents/hub/runs.py",
        "app:file:evo_agents/kg/ppr.py",
        "app:file:evo_agents/kg/serve_search.py",
        "app:file:a/dup.py",
        "app:file:b/dup.py",
        "other:file:evo_agents/kg/unique.py",
        "symbol:app:evo_agents/hub/runs.py::MAX_CUT_PASSES",
        "symbol:app:a/dup.py::twice",
        "symbol:app:b/dup.py::twice",
    ]
    return kg_health_eval.GraphCommits(FakeGraph([{"id": i, "kind": "File"} for i in ids], {}))


def test_an_identifier_question_whose_file_moved_is_remapped_to_the_file_of_its_one_live_symbol():
    commits = moved_graph()
    q = kg_health_eval.Question(
        "identifier-demo-MAX_CUT_PASSES", "MAX_CUT_PASSES", "identifier", "demo", "app", (("app", "old/runs.py"),)
    )
    kept, skipped = kg_health_eval.drop_stale([q], commits, "demo")
    assert skipped == [] and kept[0].files == (("app", "evo_agents/hub/runs.py"),)
    assert commits.remapped == {q.id}
    assert kg_health_eval.score([], [], 0, None, remapped=len(commits.remapped))["remapped"] == 1


def test_a_question_whose_file_moved_is_remapped_to_the_one_live_file_of_its_basename():
    commits = moved_graph()
    q = kg_health_eval.Question("w", "ppr walk", "where", "demo", "app", (("app", "evo_agents/old/ppr.py"),))
    kept, skipped = kg_health_eval.drop_stale([q], commits, "demo")
    assert skipped == [] and kept[0].files == (("app", "evo_agents/kg/ppr.py"),)
    assert commits.remapped == {"w"}


def test_a_question_whose_basename_is_ambiguous_or_in_another_repo_stays_skipped_as_stale():
    commits = moved_graph()
    ambiguous = kg_health_eval.Question("amb", "dup", "where", "demo", "app", (("app", "old/dup.py"),))
    elsewhere = kg_health_eval.Question("else", "unique", "where", "demo", "app", (("app", "old/unique.py"),))
    absent = kg_health_eval.Question("none", "nothing", "where", "demo", "app", (("app", "old/nothing.py"),))
    symbol = kg_health_eval.Question("sym", "twice", "identifier", "demo", "app", (("app", "old/gone.py"),))
    kept, skipped = kg_health_eval.drop_stale([ambiguous, elsewhere, absent, symbol], commits, "demo")
    assert kept == [] and [(s.step, s.reason) for s in skipped] == [
        (i, "stale_answers") for i in ("amb", "else", "none", "sym")
    ]
    assert commits.remapped == set()
    assert kg_health_eval.score(kept, skipped, 0, None)["remapped"] == 0


def package_graph() -> kg_health_eval.GraphCommits:
    ids = [
        "app:file:evo_agents/kg/serve/core.py",
        "app:file:evo_agents/kg/serve/__init__.py",
        "app:file:evo_agents/kg/cli/serve.py",
        "app:file:evo_agents/kg/store/__init__.py",
        "app:file:evo_agents/hub/store.py",
        "app:file:evo_agents/kg/ppr.py",
    ]
    return kg_health_eval.GraphCommits(FakeGraph([{"id": i, "kind": "File"} for i in ids], {}))


def test_a_question_whose_module_became_a_package_is_remapped_to_its_core_or_init_over_a_basename_twin():
    commits = package_graph()
    serve = kg_health_eval.Question("serve", "serve", "where", "demo", "app", (("app", "evo_agents/kg/serve.py"),))
    store = kg_health_eval.Question("store", "store", "where", "demo", "app", (("app", "evo_agents/kg/store.py"),))
    kept, skipped = kg_health_eval.drop_stale([serve, store], commits, "demo")
    assert skipped == [] and [q.files for q in kept] == [
        (("app", "evo_agents/kg/serve/core.py"),),
        (("app", "evo_agents/kg/store/__init__.py"),),
    ]
    assert commits.remapped == {"serve", "store"}


def renamed_graph(
    ids: list[str], renames: list[list[str]], symbols: list[str] | None = None
) -> kg_health_eval.GraphCommits:
    commit = {
        "id": "app:commit:" + "a" * 40,
        "kind": "Commit",
        "rev_time": "2026-01-01T00:00:00Z",
        "props": {"repo": "app", "sha": "a" * 40, "files": 1, "renames": renames},
    }
    files = [{"id": f"app:file:{i}", "kind": "File"} for i in ids]
    found = [{"id": f"symbol:app:{i}", "kind": "Symbol"} for i in symbols or []]
    return kg_health_eval.GraphCommits(FakeGraph([*files, *found, commit], {}))


def ask(commits: kg_health_eval.GraphCommits, path: str):
    q = kg_health_eval.Question("q", "where", "where", "demo", "app", (("app", path),))
    return kg_health_eval.drop_stale([q], commits, "demo")


def test_a_recorded_rename_from_a_prefix_to_a_directory_remaps_the_question():
    commits = renamed_graph(["hub/cli/memory.py", "hub/cli/other.py"], [["hub/cli_memory.py", "hub/cli/memory.py"]])
    kept, skipped = ask(commits, "hub/cli_memory.py")
    assert skipped == [] and kept[0].files == (("app", "hub/cli/memory.py"),)
    assert commits.remapped == {"q"}


def test_a_recorded_rename_resolves_a_basename_that_two_live_files_share():
    commits = renamed_graph(["a/ledger.py", "b/ledger.py"], [["old/ledger.py", "b/ledger.py"]])
    kept, skipped = ask(commits, "old/ledger.py")
    assert skipped == [] and kept[0].files == (("app", "b/ledger.py"),)


def test_a_two_hop_rename_chain_reaches_the_live_file():
    commits = renamed_graph(
        ["guards/test_runs.py"],
        [["worker/broad_tests.py", "worker/runs.py"], ["worker/runs.py", "guards/test_runs.py"]],
    )
    kept, skipped = ask(commits, "worker/broad_tests.py")
    assert skipped == [] and kept[0].files == (("app", "guards/test_runs.py"),)


def test_a_rename_chain_ending_in_a_deleted_file_stays_stale_even_with_a_basename_twin():
    commits = renamed_graph(["elsewhere/runs.py"], [["worker/runs.py", "worker/gone.py"]])
    kept, skipped = ask(commits, "worker/runs.py")
    assert kept == [] and len(skipped) == 1 and commits.remapped == set()


def identifier_ask(commits: kg_health_eval.GraphCommits, path: str):
    q = kg_health_eval.Question("q", "walk_ppr", "identifier", "demo", "app", (("app", path),))
    return kg_health_eval.drop_stale([q], commits, "demo")


def test_an_identifier_follows_its_live_symbol_rather_than_a_rename_to_another_file():
    commits = renamed_graph(["pkg/core.py", "pkg/walk.py"], [["pkg/old.py", "pkg/core.py"]], ["pkg/walk.py::walk_ppr"])
    kept, skipped = identifier_ask(commits, "pkg/old.py")
    assert skipped == [] and kept[0].files == (("app", "pkg/walk.py"),)
    assert commits.remapped == {"q"}


def test_an_identifier_whose_rename_chain_ends_in_a_deleted_file_remaps_to_its_live_symbol_file():
    commits = renamed_graph(["pkg/walk.py"], [["pkg/old.py", "pkg/gone.py"]], ["pkg/walk.py::walk_ppr"])
    kept, skipped = identifier_ask(commits, "pkg/old.py")
    assert skipped == [] and kept[0].files == (("app", "pkg/walk.py"),)


def test_an_identifier_defined_in_two_files_or_none_follows_the_recorded_rename():
    ids, renames = ["pkg/core.py", "pkg/walk.py", "pkg/other.py"], [["pkg/old.py", "pkg/core.py"]]
    twice = renamed_graph(ids, renames, ["pkg/walk.py::walk_ppr", "pkg/other.py::walk_ppr"])
    assert identifier_ask(twice, "pkg/old.py")[0][0].files == (("app", "pkg/core.py"),)
    assert identifier_ask(renamed_graph(ids, renames), "pkg/old.py")[0][0].files == (("app", "pkg/core.py"),)


def test_a_non_identifier_question_ignores_the_symbol_and_follows_the_rename():
    commits = renamed_graph(["pkg/core.py", "pkg/walk.py"], [["pkg/old.py", "pkg/core.py"]], ["pkg/walk.py::walk_ppr"])
    kept, _ = ask(commits, "pkg/old.py")
    assert kept[0].files == (("app", "pkg/core.py"),)


def test_a_moved_file_with_no_package_of_its_name_still_remaps_by_its_unique_basename():
    commits = package_graph()
    q = kg_health_eval.Question("w", "ppr walk", "where", "demo", "app", (("app", "evo_agents/old/ppr.py"),))
    kept, skipped = kg_health_eval.drop_stale([q], commits, "demo")
    assert skipped == [] and kept[0].files == (("app", "evo_agents/kg/ppr.py"),)
    assert commits.remapped == {"w"}


def test_the_signal_row_is_the_holdout_row_and_never_the_all_questions_row_of_a_set_that_asked_holdout():
    holdout_row = {"hit@5": 0.5, "tokens_per_file": 10.0}
    methods_row = {"hit@5": 1.0, "tokens_per_file": 99.0}
    methods = {"kg_search": methods_row}

    present = {"holdout": {"kg_search": holdout_row}, "methods": methods, "set": {"holdout_asked": 3}}
    assert kg_health_eval.signal_row(present) == holdout_row
    assert kg_health_eval.hit_percent(present) == 50.0 and kg_health_eval.tokens_per_file(present) == 10.0

    asked_none_scored = {"holdout": None, "methods": methods, "set": {"holdout_asked": 3}}
    assert kg_health_eval.signal_row(asked_none_scored) is None
    assert kg_health_eval.hit_percent(asked_none_scored) is None
    assert kg_health_eval.tokens_per_file(asked_none_scored) is None

    no_holdout_asked = {"holdout": None, "methods": methods, "set": {"holdout_asked": 0}}
    assert kg_health_eval.signal_row(no_holdout_asked) == methods_row
    assert kg_health_eval.signal_row({"methods": methods}) == methods_row


def test_the_slow_count_takes_the_questions_of_n_and_p95_and_only_when_asked():
    from evo_agents.kg.eval.core import Outcome

    def asked(qid: str, ms: float, **kw):
        question = kg_health_eval.Question(qid, "where", "where", "demo", "app", (("app", "a.py"),))
        return Outcome(question, "kg_search", ranks=[1], count=1, tokens=10, ms=ms, **kw)

    outcomes = [
        asked("a", 999.96),
        asked("b", 999.94),
        asked("c", 5000.0, error="boom"),
        asked("d", 9000.0, skipped="x"),
    ]
    row = kg_health_eval.summarize(outcomes, kg_health_eval.ALL_TYPES, "kg_search", slow_ms=1000.0)
    assert (row["n"], row["skipped"], row["slow"], row["slow_ms"]) == (3, 1, 2, 1000.0)
    plain = kg_health_eval.summarize(outcomes, kg_health_eval.ALL_TYPES, "kg_search")
    assert "slow" not in plain and "slow_ms" not in plain
