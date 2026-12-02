import json

from evo_agents.kg.pipeline.link import Linker
from evo_agents.kg.pipeline.link_forms import is_placeholder, looks_like_symbol
from evo_agents.kg.pipeline.link_index import build_index
from evo_agents.kg.pipeline.stages import map_item
from evo_agents.kg.snapshot.core import StoreRows
from tests.kg.built import rows_of, snapshot_of, sync_build
from tests.kg.projects import commit, make_project, write

INDEX = """# Index

See [the extras](extra/) and [the acme tenant](tenants/acme/), the [app package](/app) and
[a missing tenant](tenants/nobody/).
"""


def live_edges(rows: StoreRows) -> dict[str, tuple]:
    """The edges of a build by id: (src, rel, dst, status)."""
    return {r[0]: (r[1], r[2], r[3], r[5]) for r in rows.edges}


def item_units(rows: StoreRows, item_id: str) -> set[str]:
    return {r[0] for r in rows.units if r[1] == item_id}


def node_ids(rows: StoreRows) -> set[str]:
    return {r[0] for r in rows.nodes}


def predict_retraction(rows: StoreRows, removed_units: set[str]) -> set[str]:
    """Evaluate the build's provenance circuit with ``removed_units`` set to false: the elements that would die."""
    derivs: dict[str, list[tuple[list, list]]] = {}
    for elem, units, needs in rows.derivations:
        derivs.setdefault(elem, []).append((json.loads(units), json.loads(needs)))
    alive = set(derivs)
    changed = True
    while changed:
        changed = False
        for elem in list(alive):
            if not any(not (set(u) & removed_units) and all(n in alive for n in needs) for u, needs in derivs[elem]):
                alive.discard(elem)
                changed = True
    return set(derivs) - alive


def tree_project(tmp_path, kg_env):
    project = make_project(tmp_path, kg_env)
    app = tmp_path / "demo-app"
    write(app / "docs/index.md", INDEX)
    write(app / "docs/extra/one.md", "# One\n\nFirst extra.\n")
    write(app / "docs/extra/two.md", "# Two\n\nSecond extra.\n")
    write(app / "docs/tenants/acme/readme.md", "# Acme\n\nA tenant.\n")
    commit(app)
    return project, app


def test_directory_nodes_chain_up_to_the_repo_root(tmp_path, kg_env):
    project, _ = tree_project(tmp_path, kg_env)
    sync_build(project)
    view = snapshot_of(project).view()
    edges = {(s, r, d) for s, r, d, _ in live_edges(rows_of(project)).values()}

    acme = view.node("dir:app:docs/tenants/acme")
    assert acme["kind"] == "Directory"
    assert acme["name"] == "docs/tenants/acme/"
    assert acme["props"] == {"path": "docs/tenants/acme", "repo": "app"}
    assert ("app:file:docs/tenants/acme/readme.md", "child_of", "dir:app:docs/tenants/acme") in edges
    assert ("dir:app:docs/tenants/acme", "child_of", "dir:app:docs/tenants") in edges
    assert ("dir:app:docs/tenants", "child_of", "dir:app:docs") in edges
    assert ("app:file:app/search.py", "child_of", "dir:app:app") in edges  # a File, not only Documents
    assert not any(s == "dir:app:docs" and r == "child_of" for s, r, _ in edges)  # the root is no node
    assert ("harness:file:plans/active/demo.yaml", "child_of", "dir:demo-harness:plans/active") in edges
    assert ("dir:demo-harness:plans/active", "child_of", "dir:demo-harness:plans") in edges

    # One node per directory however many items sit under it, derived once per item: an OR.
    docs = view.derivations("dir:app:docs")
    assert len(docs) == 6
    assert all(len(d["units"]) == 1 and d["units"][0].startswith("app:file:docs/") for d in docs)


def test_directory_mentions_resolve_as_parsed(tmp_path, kg_env):
    project, _ = tree_project(tmp_path, kg_env)
    report = sync_build(project)
    mentions = {(s, d): status for s, r, d, status in live_edges(rows_of(project)).values() if r == "mentions"}
    index = "app:file:docs/index.md#index"
    assert mentions[(index, "dir:app:docs/extra")] == "parsed"  # trailing slash, relative to the document
    assert mentions[(index, "dir:app:docs/tenants/acme")] == "parsed"
    assert mentions[(index, "dir:app:app")] == "parsed"  # exact match of a directory from the repo root
    app = next(s for s in report.coverage["sources"] if s["id"] == "app")
    assert "tenants/nobody/" in app["samples"]["dangling"]


def test_directory_path_target_prefers_a_file_and_honours_a_trailing_slash():
    records = [
        {"id": "b:file:tools", "kind": "config", "props": {"path": "tools", "repo": "b"}},
        {"id": "a:file:tools/run.sh", "kind": "code", "props": {"path": "tools/run.sh", "repo": "a"}},
        {"id": "a:file:docs/x.md", "kind": "markdown", "props": {"path": "docs/x.md", "repo": "a"}},
    ]
    index = build_index({r["id"]: map_item(r, r["id"].split(":")[0], True) for r in records}, [])
    assert index["dir"]["tools"] == [{"node": "dir:a:tools", "repo": "a"}]
    assert "tools/run.sh" not in index["dir"]  # a file is never a directory

    outside = Linker(index, "c:file:readme.md", "c", "readme.md")
    assert outside.path_target("tools", None) == ("b:file:tools", "resolved")  # a file wins over a directory
    assert outside.path_target("tools/", None) == ("dir:a:tools", "parsed")  # a trailing slash names a directory
    assert outside.path_target("tools", "a") == ("dir:a:tools", "parsed")
    inside = Linker(index, "a:file:docs/x.md", "a", "docs/x.md")
    assert inside.path_target("../tools", None) == ("dir:a:tools", "parsed")  # its own repo comes first
    assert inside.path_target("tools", None) == ("dir:a:tools", "parsed")
    assert inside.path_target("missing/", None) == (None, "dangling")


def test_directory_nodes_only_for_repo_tree_connectors():
    record = {"id": "wiki:page:a/b", "kind": "page", "props": {"path": "a/b", "repo": "wiki"}}
    assert not [f for f in map_item(record, "wiki") if f.get("kind") == "Directory"]


def test_directory_retracts_with_the_last_item_under_it(tmp_path, kg_env):
    project, app = tree_project(tmp_path, kg_env)
    sync_build(project)
    rows1 = rows_of(project)
    one, two = "app:file:docs/extra/one.md", "app:file:docs/extra/two.md"
    extra = "dir:app:docs/extra"

    # One item left under the directory keeps it alive.
    predicted = predict_retraction(rows1, item_units(rows1, one))
    assert extra not in predicted
    (app / "docs/extra/one.md").unlink()
    commit(app)
    second = sync_build(project, verify=True, cold=True)
    assert second.verify["match"], second.verify
    assert second.memo["map"]["misses"] == 1  # the other items' map entries stay valid; the new commit is new
    rows2 = rows_of(project)
    assert extra in node_ids(rows2)
    assert one not in node_ids(rows2)

    # Removing the last one retracts the directory, its own child_of edge and the link to it, nothing more.
    predicted = predict_retraction(rows2, item_units(rows2, two))
    assert extra in predicted and "dir:app:docs" not in predicted
    before_nodes, before_edges = node_ids(rows2), live_edges(rows2)
    (app / "docs/extra/two.md").unlink()
    commit(app)
    third = sync_build(project, verify=True)
    assert third.verify["match"], third.verify
    rows3 = rows_of(project)
    assert extra not in node_ids(rows3)
    assert "dir:app:docs" in node_ids(rows3)
    assert before_nodes - node_ids(rows3) == {e for e in predicted if e in before_nodes}
    retracted = {before_edges[e][:3] for e in set(before_edges) - set(live_edges(rows3))}
    assert retracted == {before_edges[e][:3] for e in predicted if e in before_edges}
    assert (extra, "child_of", "dir:app:docs") in retracted
    assert ("app:file:docs/index.md#index", "mentions", extra) in retracted


def short_path_index() -> dict:
    paths = {
        "a": ["pkg/__init__.py", "pkg/hub/__init__.py", "pkg/hub/runs.py", "docs/guide/x.md", "docs/guide/notes.md"],
        "b": ["docs/readme.md", "docs/plans/notes.md"],
    }
    records = [
        {"id": f"{r}:file:{p}", "kind": "markdown" if p.endswith(".md") else "code", "props": {"path": p, "repo": r}}
        for r, ps in paths.items()
        for p in ps
    ]
    return build_index({r["id"]: map_item(r, r["id"].split(":")[0], True) for r in records}, [])


def test_a_short_path_resolves_by_the_document_by_package_roots_and_by_a_unique_tail():
    index = short_path_index()
    assert index["roots"] == {"a": ["pkg"]}  # a top-level package: a directory with __init__.py, its parent none
    doc = Linker(index, "a:file:docs/guide/x.md", "a", "docs/guide/x.md")
    other = Linker(index, "b:file:docs/readme.md", "b", "docs/readme.md")
    assert doc.path_target("notes.md", None, guess=True) == ("a:file:docs/guide/notes.md", "parsed")  # its directory
    assert doc.path_target("hub/runs.py", None) == (None, "dangling")  # strict: from the repo root only
    assert doc.path_target("hub/runs.py", None, guess=True) == ("a:file:pkg/hub/runs.py", "resolved")  # a root
    assert other.path_target("hub/runs.py", None, guess=True) == ("a:file:pkg/hub/runs.py", "resolved")  # another's
    assert other.path_target("guide/notes.md", None, guess=True) == ("a:file:docs/guide/notes.md", "resolved")  # tail
    assert doc.path_target("plans/notes.md", None, guess=True) == ("b:file:docs/plans/notes.md", "resolved")


def test_a_path_whose_directory_no_repo_holds_is_outside_the_project():
    doc = Linker(short_path_index(), "a:file:docs/guide/x.md", "a", "docs/guide/x.md")
    assert doc.path_target("vendor/lib/thing.py", None, guess=True) == (None, "outside")
    assert doc.path_target("docs/missing.md", None, guess=True) == (None, "dangling")  # docs/ is the project's
    assert doc.path_target("missing.md", None, guess=True) == (None, "dangling")  # a bare name stays counted


def test_a_path_from_the_root_of_a_docs_bundle_resolves_in_its_own_repo():
    doc = Linker(short_path_index(), "a:file:docs/guide/x.md", "a", "docs/guide/x.md")
    assert doc.path_target("/guide/notes.md", None) == (None, "dangling")  # strict: from the repo root only
    assert doc.path_target("/guide/notes.md", None, guess=True) == ("a:file:docs/guide/notes.md", "resolved")
    assert doc.path_target("/docs/guide/notes.md", None, guess=True) == ("a:file:docs/guide/notes.md", "resolved")
    assert doc.path_target("/plans/notes.md", None, guess=True) == (None, "dangling")  # repo b's: not its site
    assert doc.path_target("/guide/missing.md", None, guess=True) == (None, "dangling")  # docs/guide is the project's
    assert doc.path_target("/v1/worker/runs.json", None, guess=True) == (None, "outside")  # a route, not a file


def test_a_root_path_prefers_the_bundle_above_the_document_to_a_fixture_copy():
    paths = ["docs/plan/p.md", "docs/lines/one.md", "tests/fixtures/lines/one.md", "tests/fixtures/plan/q.md"]
    records = [{"id": f"a:file:{p}", "kind": "markdown", "props": {"path": p, "repo": "a"}} for p in paths]
    index = build_index({r["id"]: map_item(r, "a", True) for r in records}, [])
    doc = Linker(index, "a:file:docs/plan/p.md", "a", "docs/plan/p.md")
    fixture = Linker(index, "a:file:tests/fixtures/plan/q.md", "a", "tests/fixtures/plan/q.md")
    assert doc.path_target("/lines/one.md", None, guess=True) == ("a:file:docs/lines/one.md", "resolved")
    assert fixture.path_target("/lines/one.md", None, guess=True) == ("a:file:tests/fixtures/lines/one.md", "resolved")
    commit = Linker(index, "a:commit:1", "a", None)
    assert commit.path_target("/lines/one.md", None, guess=True) == (None, "ambiguous")  # no bundle above it


def test_a_plain_lower_case_word_is_not_a_symbol():
    assert not looks_like_symbol("search") and not looks_like_symbol("__init__")
    assert all(looks_like_symbol(n) for n in ("rank_results", "Server", "app.search", "getUser"))


def test_a_short_name_goes_to_the_nearest_symbol_and_stays_ambiguous_on_a_tie():
    index = short_path_index()
    one = {"node": "s:a:pkg/hub/runs.py::Run", "repo": "a", "path": "pkg/hub/runs.py"}
    two = {"node": "s:a:pkg/worker/runs.py::Run", "repo": "a", "path": "pkg/worker/runs.py"}
    far = {"node": "s:b:web/runs.py::Run", "repo": "b", "path": "web/runs.py"}
    assert Linker(index, "a:file:docs/x.md", "a", "docs/x.md").nearest([far, one]) == one["node"]  # its repo
    hub = Linker(index, "a:file:pkg/hub/notes.md", "a", "pkg/hub/notes.md")
    assert hub.nearest([one, two]) == one["node"]  # the most directories shared with the document
    assert Linker(index, "a:file:docs/worker-guide.md", "a", "docs/worker-guide.md").nearest([one, two]) == two["node"]
    commit = Linker(index, "a:commit:1", "a", None)
    commit.touched = frozenset({"pkg/worker/runs.py"})
    assert commit.nearest([one, two]) == two["node"]  # a file the commit changed
    assert Linker(index, "a:file:docs/x.md", "a", "docs/x.md").nearest([one, two]) is None  # still tied


def test_a_url_is_dangling_only_in_a_collection_some_item_is_in():
    records = [
        {"id": "a:file:docs/x.md", "kind": "markdown", "props": {"path": "docs/x.md", "repo": "a"}},
        {"id": "hub:chat:30", "kind": "chat", "props": {"url": "https://hub.test/chats/30"}},
        {"id": "a:pr:1", "kind": "pull_request", "props": {"url": "https://github.com/acme/a/pull/1"}},
    ]
    facts = {r["id"]: map_item(r, r["id"].split(":")[0], True) for r in records}
    index = build_index(facts, [])
    index["url"].update({"https://hub.test/chats/30": "hub:chat:30", "https://github.com/acme/a/pull/1": "a:pr:1"})
    index["url_prefix"] = {"https://hub.test/chats", "https://github.com/acme/a/pull"}
    doc = Linker(index, "a:file:docs/x.md", "a", "docs/x.md")
    doc.scan(
        "a:file:docs/x.md",
        "u",
        "See https://hub.test/chats/30, https://hub.test/chats/31, https://hub.test/v1/health, https://hub.test,"
        " https://github.com/acme/a/pull/2 and https://github.com/acme/a/actions/runs/9.",
    )
    assert doc.stats["resolved"] == 1
    assert doc.samples["dangling"] == ["https://hub.test/chats/31", "https://github.com/acme/a/pull/2"]


def test_the_collection_of_a_url():
    from evo_agents.kg.pipeline.link_forms import url_prefix

    assert url_prefix("https://hub.test/chats/30") == "https://hub.test/chats"
    assert url_prefix("https://hub.test/p/demo/plans/one") == "https://hub.test/p/demo/plans"
    assert url_prefix("https://hub.test") == "https://hub.test"
    assert url_prefix("https://github.com/acme/a/pull/1") == "https://github.com/acme/a/pull"
    assert url_prefix("https://github.com/acme/a/blob/main/docs/x.md") == "https://github.com/acme/a/blob"
    assert url_prefix("https://git.acme.test/g/a/-/merge_requests/3") == "https://git.acme.test/g/a/-/merge_requests"


def test_a_module_level_upper_case_name_is_a_constant_symbol():
    from evo_agents.kg.extract.python import extract

    found = extract(
        "import os\nMAX_TUNE = 80\n_CACHE: str = 'kg'\nlower = 1\nMAX_TUNE = 90\n\ndef f():\n    X = 1\n", "a/b.py"
    )
    constants = [(s["qualname"], s["line"]) for s in found["symbols"] if s["kind"] == "constant"]
    assert constants == [("MAX_TUNE", 2), ("_CACHE", 3)]  # the first assignment; not a lower-case name or a local


def test_a_name_only_constants_of_several_modules_hold_is_not_ambiguous():
    index = short_path_index()
    one = {"node": "s:a:pkg/hub/runs.py::CACHE", "repo": "a", "path": "pkg/hub/runs.py", "constant": True}
    two = {"node": "s:a:pkg/worker/runs.py::CACHE", "repo": "a", "path": "pkg/worker/runs.py", "constant": True}
    index["symname"]["CACHE"] = [one, two]
    index["symname"]["Run"] = [{**one, "node": "s:a:pkg/hub/runs.py::Run", "constant": False}, {**two, "node": "x"}]
    doc = Linker(index, "a:file:docs/x.md", "a", "docs/x.md")
    doc.scan("a:file:docs/x.md", "u", "The `CACHE` of a module and the `Run` of another.")
    assert doc.stats.get("ambiguous", 0) == 1 and doc.samples.get("ambiguous") == ["Run"]


def test_a_path_with_spaces_and_a_capitals_document_at_a_repo_root_link_when_they_are_files():
    paths = {"h": ["CLUSTER.md", "AGENTS.md", "reports/Backend tập trung cho agent.md"], "a": ["AGENTS.md"]}
    records = [
        {"id": f"{r}:file:{p}", "kind": "markdown", "props": {"path": p, "repo": r}}
        for r, ps in paths.items()
        for p in ps
    ]
    index = build_index({r["id"]: map_item(r, r["id"].split(":")[0], True) for r in records}, [])
    step = Linker(index, "plan:p", None, None)
    step.scan(
        "plan:p/step:1",
        "u",
        "Viết reports/Backend tập trung cho agent.md (281 dòng: kiến trúc), cập nhật CLUSTER.md và AGENTS.md; "
        "reports/Không có tệp này.md, README.md và lower.md không là tệp nào.",
        repo="h",
    )
    linked = {e["dst"] for e in step.edges.values() if e["src"] == "plan:p/step:1"}
    assert linked == {"h:file:reports/Backend tập trung cho agent.md", "h:file:CLUSTER.md", "h:file:AGENTS.md"}
    assert not step.samples.get("dangling")  # a spaced or root name that is no file is not counted as missing


def test_a_path_whose_directories_hold_spaces_links_its_longest_tail_that_is_a_file():
    paths = {
        "h": [
            "research_notes/Browser cho agent/literature.md",
            "research_notes/Vòng tự vận hành/literature.md",
            "reports/A B.md",
            "docs/hub.md",
        ]
    }
    records = [
        {"id": f"{r}:file:{p}", "kind": "markdown", "props": {"path": p, "repo": r}}
        for r, ps in paths.items()
        for p in ps
    ]
    index = build_index({r["id"]: map_item(r, r["id"].split(":")[0], True) for r in records}, [])
    doc = Linker(index, "h:file:reports/x.md", "h", "reports/x.md")
    doc.scan(
        "h:file:reports/x.md",
        "u",
        "Căn cứ ở `research_notes/Browser cho agent/literature.md`; khảo sát ở research_notes/Vòng tự vận hành/literature.md, "
        "xem docs/hub.md và research_notes/Vòng tự vận hành/literature.md; reports/A B.md và research_notes/Không có/x.md.",
    )
    linked = [e["dst"] for e in doc.edges.values() if e["src"] == "h:file:reports/x.md"]
    assert set(linked) == {f"h:file:{p}" for p in paths["h"]}  # docs/hub.md before a spaced path still links
    assert not doc.samples.get("dangling") and not doc.samples.get("ambiguous")  # no `agent/literature.md` tail


def unseen_index() -> dict:
    """Repo ``a`` read with its history, ``b`` read, ``cli`` declared in harness.yaml and read by no source."""
    paths = {
        "a": [
            "pkg/__init__.py",
            "pkg/hub/runs/__init__.py",
            "tests/test_real.py",
            "plans/active/o.yaml",
            "plans/completed/p.yaml",
        ],
        "b": ["docs/readme.md", "scripts/gate.py"],
    }
    records = [
        {"id": f"{r}:file:{p}", "kind": "code", "props": {"path": p, "repo": r}} for r, ps in paths.items() for p in ps
    ]
    facts = {r["id"]: map_item(r, r["id"].split(":")[0], True) for r in records}
    facts["h:file:harness.yaml"] = [
        {"t": "ident", "type": "repo", "key": name, "node": f"repo:{name}"} for name in ("a", "b", "cli")
    ]
    facts["a:commit:1"] = [
        {
            "t": "ident",
            "type": "commit",
            "key": "1" * 40,
            "repo": "a",
            "node": "a:commit:1",
            "paths": ["pkg/hub/old.py"],
        }
    ]
    return build_index(facts, [])


def dangling_of(index: dict, item: str, path: str | None, text: str, repo: str | None = None) -> list[str]:
    linker = Linker(index, item, "a" if path else None, path)
    linker.dated = linker.dated or ":commit:" in item
    linker.scan(item, "u", text, repo=repo)
    return linker.samples["dangling"]


def test_a_module_that_became_a_package_names_its_init():
    doc = Linker(unseen_index(), "a:file:docs/x.md", "a", "docs/x.md")
    assert doc.path_target("pkg/hub/runs.py", None) == ("a:file:pkg/hub/runs/__init__.py", "resolved")
    assert doc.path_target("hub/runs.py", None, guess=True) == ("a:file:pkg/hub/runs/__init__.py", "resolved")
    assert doc.path_target("pkg/hub/gone.py", None) == (None, "dangling")


def test_a_path_of_a_tree_no_source_reads_is_outside():
    index = unseen_index()
    assert index["read_repos"] == {"a", "b"}
    text = (
        "(cd ~/github/cli && pytest -q tests/test_cli.py) && pytest -q tests/test_gone.py; "
        "cli `tests/test_two.py` passed, tests/test_three.py of cli too, cli:tests/test_four.py, "
        "evo-hub@cli:hooks/hooks.json, and `cd ~/github/b && python scripts/gate.py`.\n"
        "| cli | `scripts/verify.py` |\n| a | `scripts/missing.py` |"
    )
    assert dangling_of(index, "a:file:docs/x.md", "docs/x.md", text) == ["tests/test_gone.py", "scripts/missing.py"]
    linker = Linker(index, "a:file:docs/x.md", "a", "docs/x.md")
    linker.scan("a:file:docs/x.md", "u", "cd ~/github/b && python scripts/gate.py")
    assert {e["dst"] for e in linker.edges.values()} == {"b:file:scripts/gate.py"}  # read in the tree it is of
    assert dangling_of(index, "plan:p/step:1", None, "Run tests/test_cli.py and scripts/x_gate.py.", repo="cli") == []


def test_placeholders_lockfiles_and_fixtures_name_no_missing_file():
    index = unseen_index()
    text = "Add tests/test_x.py, plans/active/x.yaml, release/X.Y.Z, docs/name.png and docs/package-lock.json."
    assert dangling_of(index, "a:file:docs/x.md", "docs/x.md", text) == []
    assert dangling_of(index, "a:file:tests/fixtures/x.md", "tests/fixtures/x.md", "See docs/gone.md.") == []
    assert dangling_of(index, "a:file:docs/x.md", "docs/x.md", "See docs/gone.md.") == ["docs/gone.md"]
    assert is_placeholder("tests/test_x.py") and is_placeholder("release/X.Y.Z") and is_placeholder("images/name.png")
    assert not is_placeholder("tests/test_runs.py") and not is_placeholder("docs/foo_runner.md")


def test_a_dated_item_names_a_file_of_the_history_and_a_closed_plan_by_its_new_path():
    index = unseen_index()
    text = "Moved pkg/hub/old.py and hub/old.py; tests/test_gone.py never was."
    assert dangling_of(index, "a:commit:2", None, text) == ["tests/test_gone.py"]
    assert dangling_of(index, "h:file:plans/completed/q.yaml", "plans/completed/q.yaml", text) == ["tests/test_gone.py"]
    assert dangling_of(index, "a:file:docs/x.md", "docs/x.md", text) == [
        "pkg/hub/old.py",
        "hub/old.py",
        "tests/test_gone.py",
    ]
    linker = Linker(index, "a:file:docs/x.md", "a", "docs/x.md")
    linker.scan("a:file:docs/x.md", "u", "The plan plans/active/p.yaml is done.")
    assert {e["dst"] for e in linker.edges.values()} == {"a:file:plans/completed/p.yaml"}
