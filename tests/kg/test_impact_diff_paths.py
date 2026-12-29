import subprocess

import pytest

from evo_agents.kg.impact import diff_lines
from tests.kg.built import sync_build
from tests.kg.hub_graph import hub_session
from tests.kg.projects import commit, make_project, write

NAMES = [
    "plain.py",
    "dir name/with space.py",
    "đội/app/search.py",
    "café.txt",
    "文件.md",
    "😀.py",
    "tab\there.py",
    "new\nline.py",
    'quo"te.py',
    "back\\slash.py",
    "lit\\303\\251.py",
    "\x01ctl.py",
    "x b/y.py",
]
CHANGES = ["add", "modify", "delete", "rename", "binary"]


def git(repo, *args, quote="true"):
    run = subprocess.run(["git", "-c", f"core.quotePath={quote}", *args], cwd=repo, check=True, capture_output=True)
    return run.stdout


def text_of(tag, second="two"):
    return f"one {tag}\n{second} {tag}\nthree {tag}\nfour {tag}\n".encode()


def binary_of(tag, second=b"\x01"):
    return b"\x00\xff" + second + tag.encode() + b"\x00" * 64


def put(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def changed_repo(root, change):
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.email", "dev@lumenops.example")
    git(root, "config", "user.name", "dev")
    pairs = [(name, f"twin/{i}.txt") for i, name in enumerate(NAMES)]
    make = binary_of if change == "binary" else text_of
    for name, twin in pairs:
        if change != "add":
            put(root, name, make(name.encode("unicode_escape").decode()))
            put(root, twin, make(twin))
    put(root, "keep.txt", b"base\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    for name, twin in pairs:
        for path in (name, twin):
            tag = path.encode("unicode_escape").decode()
            if change == "add":
                put(root, path, text_of(tag))
            elif change == "modify":
                put(root, path, text_of(tag, "TWO"))
            elif change == "delete":
                (root / path).unlink()
            elif change == "rename":
                put(root, f"moved/{path}", (root / path).read_bytes())
                (root / path).unlink()
            else:
                put(root, path, binary_of(tag, b"\x02"))
    git(root, "add", "-A")
    moved = [(f"moved/{n}", f"moved/{t}") for n, t in pairs] if change == "rename" else pairs
    return moved


@pytest.mark.parametrize("quote", ["true", "false"])
@pytest.mark.parametrize("change", CHANGES)
def test_diff_paths_match_git_names_for_every_change_and_quote_mode(tmp_path, change, quote):
    repo = tmp_path / "repo"
    pairs = changed_repo(repo, change)
    names = git(repo, "diff", "--cached", "-M", "--name-only", "-z", quote=quote).decode().split("\0")
    found = diff_lines(git(repo, "diff", "--cached", "-M", quote=quote).decode())
    assert found.undecodable == []
    assert set(found.lines) == {n for n in names if n}
    for name, twin in pairs:
        assert found.lines[name] == found.lines[twin]
    expected = {"add": {1, 2, 3, 4}, "modify": {1, 2}, "delete": {1, 2, 3, 4}}.get(change, set())
    assert found.lines[pairs[0][1]] == expected


def test_a_quoted_path_seeds_its_own_file_and_not_the_one_with_the_same_tail(tmp_path, kg_env):
    project = make_project(tmp_path, kg_env)
    app = tmp_path / "demo-app"
    write(app / "đội/app/search.py", "def tally(items):\n    return len(items)\n")
    commit(app, "tally")
    sync_build(project)
    write(app / "đội/app/search.py", "def tally(items):\n    return len(items) + 1\n")
    diff = git(app, "diff").decode()
    assert '"a/\\304\\221\\341\\273\\231i/app/search.py"' in diff
    found = hub_session(project, "agent").call("kg_impact", {"diff": diff})["structuredContent"]
    assert [s["id"] for s in found["seeds"]] == ["app:file:đội/app/search.py", "symbol:app:đội/app/search.py::tally"]
    assert found["impacted"] == []
    assert found["unmatched"] == [] and found["ambiguous"] == []


def test_an_undecodable_path_is_unmatched_and_never_matched_by_its_tail(tmp_path, kg_env):
    project = make_project(tmp_path, kg_env)
    sync_build(project)
    diff = (
        'diff --git "a/\\377/app/search.py" "b/\\377/app/search.py"\n'
        '--- "a/\\377/app/search.py"\n+++ "b/\\377/app/search.py"\n@@ -2 +2 @@\n-    a\n+    b\n'
    )
    found = hub_session(project, "agent").call("kg_impact", {"diff": diff})["structuredContent"]
    assert found["seeds"] == [] and found["impacted"] == []
    assert found["unmatched"] == ['"\\377/app/search.py"']


def test_a_multi_file_diff_reads_quoted_plain_renamed_and_mode_changed_files():
    diff = (
        'diff --git "a/caf\\303\\251.py" "b/caf\\303\\251.py"\nindex 1..2 100644\n'
        '--- "a/caf\\303\\251.py"\n+++ "b/caf\\303\\251.py"\n@@ -3 +3 @@\n-a\n+b\n'
        "diff --git a/run.sh b/run.sh\nold mode 100644\nnew mode 100755\n"
        "diff --git a/old name.py b/new name.py\nsimilarity index 100%\n"
        "rename from old name.py\nrename to new name.py\n"
        'diff --git a/plain.py "b/t\\tab.py"\nsimilarity index 100%\nrename from plain.py\nrename to "t\\tab.py"\n'
        "diff --git a/lit\\303.py b/lit\\303.py\n--- a/lit\\303.py\n+++ b/lit\\303.py\n@@ -1 +1 @@\n-a\n+b\n"
        'diff --git "a/\\001ctl.py" "b/\\001ctl.py"\ndeleted file mode 100644\n'
        '--- "a/\\001ctl.py"\n+++ /dev/null\n@@ -1 +0,0 @@\n-a\n'
    )
    found = diff_lines(diff)
    assert found.lines == {
        "café.py": {2, 3},
        "run.sh": set(),
        "new name.py": set(),
        "t\tab.py": set(),
        "lit\\303.py": {1},
        "\x01ctl.py": {1},
    }
    assert found.undecodable == []


@pytest.mark.parametrize(
    ("quoted", "shown"),
    [
        ('"b/bad\\9.py"', '"bad\\9.py"'),
        ('"b/bad\\q.py"', '"bad\\q.py"'),
        ('"b/\\377.py"', '"\\377.py"'),
        ('"b/\\303.py"', '"\\303.py"'),
        ('"b/\\303\\50.py"', '"\\303\\50.py"'),
        ('"b/open.py', '"open.py'),
    ],
)
def test_a_broken_escape_or_invalid_utf8_is_reported_and_never_guessed(quoted, shown):
    diff = f"--- {quoted.replace('b/', 'a/', 1)}\n+++ {quoted}\n@@ -1 +1 @@\n-a\n+b\n"
    diff += "--- a/ok.py\n+++ b/ok.py\n@@ -1 +1 @@\n-a\n+b\n"
    found = diff_lines(diff)
    assert found.lines == {"ok.py": {1}}
    assert found.undecodable == [shown]


def test_an_undecodable_path_with_no_hunk_is_reported():
    diff = 'diff --git "a/\\377.bin" "b/\\377.bin"\nBinary files "a/\\377.bin" and "b/\\377.bin" differ\n'
    found = diff_lines(diff)
    assert found.lines == {}
    assert found.undecodable == ['"\\377.bin"']


def test_hunk_lines_that_look_like_headers_and_odd_line_ends_stay_content():
    diff = (
        "diff --git a/app.py b/app.py\r\n--- a/app.py\r\n+++ b/app.py\r\n@@ -1,4 +1,4 @@\r\n"
        " keep\x0c\r\n-diff --git a/x.py b/x.py\r\n+++ b/evil.py\r\n keep\x85\r\n keep\r\n"
    )
    assert diff_lines(diff).lines == {"app.py": {1, 2}}
