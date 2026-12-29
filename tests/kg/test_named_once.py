import pytest

from evo_agents.kg.serve.search import DEFAULTED_LIMIT, NAMED_ONCE_LIMIT, named_once
from tests.kg import built
from tests.kg.projects import commit, make_project, write
from tests.kg.test_walk import ask

UNIQUE = "score_ledger_entry"
SHARED = "RESULTS"


def node(name: str) -> dict:
    return {"name": name}


def symbol_project(tmp_path, kg_env):
    project = make_project(tmp_path, kg_env)
    app = tmp_path / "demo-app"
    write(app / "app/ledger.py", f"def {UNIQUE}(entry):\n    return entry\n")
    for i in range(6):
        write(
            app / f"app/user_{i}.py",
            f"from app.ledger import {UNIQUE}\n\n\ndef use_{i}(entry):\n    return {UNIQUE}(entry)\n",
        )
        write(app / f"docs/run_{i}.md", f"# Run {i}\n\n## {SHARED}\n\nThe run kept its numbers.\n")
    commit(app, "ledger and its users")
    built.sync_build(project)
    return project


def search(project, args: dict) -> dict:
    found = ask(project, "kg_search", args)
    assert not found.get("isError"), found
    return found["structuredContent"]


def test_a_one_token_query_naming_the_top_result_alone_is_named_once():
    assert named_once([node("rank"), node("ranker"), node("rank_all")], "rank")
    assert named_once([node("rank")], " rank ")


@pytest.mark.parametrize(
    ("names", "query"),
    [
        (["rank", "rank", "ranker"], "rank"),
        (["ranker", "rank"], "rank"),
        (["Rank", "ranker"], "rank"),
        (["ship the hub", "hub"], "ship the hub"),
        ([], "rank"),
        (["", "rank"], " "),
    ],
)
def test_a_shared_name_a_lower_match_a_case_change_prose_or_nothing_is_not_named_once(names, query):
    assert not named_once([node(n) for n in names], query)


def test_a_defaulted_limit_cuts_a_name_that_one_node_holds(tmp_path, kg_env):
    project = symbol_project(tmp_path, kg_env)
    full = search(project, {"query": UNIQUE, "limit": 5})
    cut = search(project, {"query": UNIQUE, "limit": 5, DEFAULTED_LIMIT: True})
    assert full["results"][0]["name"] == UNIQUE and len(full["results"]) == 5
    assert [r["id"] for r in cut["results"]] == [r["id"] for r in full["results"]][:NAMED_ONCE_LIMIT]


def test_a_defaulted_limit_keeps_the_whole_list_for_a_name_several_nodes_hold(tmp_path, kg_env):
    project = symbol_project(tmp_path, kg_env)
    full = search(project, {"query": SHARED, "limit": 5})
    kept = search(project, {"query": SHARED, "limit": 5, DEFAULTED_LIMIT: True})
    assert sum(r["name"] == SHARED for r in full["results"]) > 1
    assert kept["results"] == full["results"]


def test_a_defaulted_limit_keeps_the_whole_list_for_prose(tmp_path, kg_env):
    project = symbol_project(tmp_path, kg_env)
    query = "where is a ledger entry scored"
    assert search(project, {"query": query, "limit": 5, DEFAULTED_LIMIT: True}) == search(
        project, {"query": query, "limit": 5}
    )
