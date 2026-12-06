from __future__ import annotations

import importlib.util
import json
import re
import sys
import textwrap

import pytest

from tests import comments, structure
from tests.comments import BASELINE, ROOT, TIGHTEN, Measures, Rules


def load_strip():
    spec = importlib.util.spec_from_file_location("strip_comments", ROOT / "scripts/strip_comments.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


strip = load_strip()


def measures_of(sources: dict[str, str]) -> Measures:
    facts = {path: comments.facts_of(path, textwrap.dedent(source)) for path, source in sources.items()}
    return Measures(facts, Rules.of(facts.values()))


def empty_baseline() -> dict[str, dict[str, int]]:
    return {section: {} for section in comments.SECTIONS}


@pytest.fixture(scope="module")
def measures() -> Measures:
    return comments.measure()


@pytest.fixture(scope="module")
def baseline() -> dict:
    return comments.load_baseline((ROOT / BASELINE).read_text(encoding="utf-8"))


def test_the_code_keeps_within_its_comment_and_docstring_budgets(measures, baseline):
    problems = comments.check(measures, baseline)
    assert not problems, structure.problems_text("Comment gate", problems)


def test_the_baseline_file_is_written_as_tighten_writes_it(baseline):
    assert (ROOT / BASELINE).read_text(encoding="utf-8") == comments.dump_baseline(baseline), f"run `{TIGHTEN}`"


def test_the_baseline_adds_or_raises_nothing_against_main(baseline):
    ref, named = structure.base_ref()
    if not structure.ref_exists(ref):
        if named:
            pytest.fail(f"{structure.BASE_ENV}={ref} names no commit in this checkout; {structure.FETCH_MAIN}")
        pytest.skip(f"{ref} is not in this checkout, so nothing is compared with main ({structure.FETCH_MAIN})")
    text = structure.file_at(ref, BASELINE)
    if text is None:
        pytest.skip(f"{ref} has no {BASELINE} yet")
    problems = comments.compare_with_main(baseline, comments.load_baseline(text), structure.renamed_files(ref))
    assert not problems, structure.problems_text(f"{BASELINE} against main", problems)


@pytest.mark.parametrize(
    ("text", "row", "directive"),
    [
        ("# noqa: E402", 3, True),
        ("# type: ignore[attr-defined]", 3, True),
        ("# pragma: no cover", 3, True),
        ("# fmt: off", 3, True),
        ("#!/usr/bin/env python3", 1, True),
        ("# the hub retries this", 3, False),
        ("# why it waits  # noqa: S603", 3, False),
        ("#", 3, False),
    ],
)
def test_a_directive_is_told_from_prose(text, row, directive):
    assert comments.is_directive(text, row) is directive


def test_the_rules_keep_the_docstrings_a_tool_reads():
    measured = measures_of(
        {
            "evo_agents/hub/server/x/models.py": '''
                """Models."""
                from pydantic import BaseModel

                class Base(BaseModel):
                    """Read by OpenAPI."""

                class Child(Base):
                    """Read by OpenAPI too."""

                class Plain:
                    """Internal."""
            ''',
            "evo_agents/hub/server/x/routes.py": '''
                @router.get("/x")
                def read():
                    """The route's description."""

                def helper():
                    """Internal."""
            ''',
            "evo_agents/plugins/api.py": '''
                def public():
                    """Plugins read it."""

                def _private():
                    """Internal."""

                class Handle:
                    def name(self):
                        """Public method."""
            ''',
            "scripts/tool.py": '''
                """Usage.

                One.
                Two.
                """
                description = __doc__
            ''',
            "evo_agents/kg/scrub.py": '''
                """Scrubs.

                It never sends.
                More.
                """
            ''',
            "tests/kg/test_scrub.py": '''
                """A test module."""
                from evo_agents.kg import scrub as scrub_module

                def test_it():
                    """Says what."""
                    assert "never" in scrub_module.__doc__
            ''',
            "evo_agents/long.py": '''
                """One.

                Two.
                Three.
                """
            ''',
        }
    )
    counts = {path: measured.counts(path) for path in measured.facts}
    assert counts["evo_agents/hub/server/x/models.py"]["disallowed_docstrings"] == 1
    assert counts["evo_agents/hub/server/x/routes.py"]["disallowed_docstrings"] == 1
    assert counts["evo_agents/plugins/api.py"]["disallowed_docstrings"] == 1
    assert counts["scripts/tool.py"] == dict.fromkeys(comments.SECTIONS, 0)
    assert counts["evo_agents/kg/scrub.py"] == dict.fromkeys(comments.SECTIONS, 0)
    assert counts["tests/kg/test_scrub.py"]["disallowed_docstrings"] == 2
    assert counts["evo_agents/long.py"]["long_module_docstrings"] == 5


def test_a_file_may_hold_two_comments_or_its_frozen_number_and_no_new_docstring():
    measured = measures_of({"evo_agents/a.py": "x = 1  # one\n# two\n# three\ndef f():\n    '''Doc.'''\n"})
    problems = comments.check(measured, empty_baseline())
    assert len(problems) == 2 and "3 comment lines" in problems[0] and "line 5 (f)" in problems[1]
    frozen = empty_baseline() | {
        "comment_lines": {"evo_agents/a.py": 3},
        "disallowed_docstrings": {"evo_agents/a.py": 1},
    }
    assert comments.check(measured, frozen) == []
    looser = empty_baseline() | {
        "comment_lines": {"evo_agents/a.py": 4},
        "disallowed_docstrings": {"evo_agents/a.py": 1},
    }
    assert any(TIGHTEN in problem for problem in comments.check(measured, looser))


def test_tighten_lowers_and_drops_but_never_adds_or_raises():
    measured = measures_of(
        {"evo_agents/a.py": "# 1\n# 2\n# 3\n# 4\n", "evo_agents/b.py": "# 1\n", "c.py": "# 1\n# 2\n# 3\n"}
    )
    frozen = empty_baseline() | {"comment_lines": {"evo_agents/a.py": 6, "evo_agents/b.py": 5, "gone.py": 3}}
    assert comments.tighten(frozen, measured)["comment_lines"] == {"evo_agents/a.py": 4}


def test_the_baseline_may_shrink_but_not_grow_against_main():
    main = empty_baseline() | {"comment_lines": {"evo_agents/a.py": 5, "evo_agents/old.py": 4}}
    branch = empty_baseline() | {"comment_lines": {"evo_agents/a.py": 6, "evo_agents/b.py": 3, "evo_agents/new.py": 4}}
    problems = comments.compare_with_main(branch, main, {"evo_agents/old.py": "evo_agents/new.py"})
    assert len(problems) == 2 and "raised from 5 to 6" in problems[0] and "evo_agents/b.py" in problems[1]


def test_report_sums_the_paths_it_is_given():
    measured = measures_of({"evo_agents/a.py": "# 1\ndef f():\n    '''Doc.'''\n", "tests/test_a.py": "# 1\n# 2\n"})
    rows = comments.report(measured, ["evo_agents"])
    assert {key: rows[key] for key in comments.SECTIONS} == {
        "comment_lines": 1,
        "disallowed_docstrings": 1,
        "long_module_docstrings": 0,
    }
    assert list(rows["files"]) == ["evo_agents/a.py"]


SOURCE = '''\
"""A module."""

from fastapi import APIRouter

router = APIRouter()


# ---------------------------------------------------------------
# Reading


@router.get("/x")
def read():
    """The route's description."""
    return 1  # the hub caches it (0174)


# x = read()
# print(x)
def helper():
    """Internal."""


class Error(Exception):
    """Internal."""


def kept():
    # a reason the code cannot say
    return 2  # noqa: S101
'''

STRIPPED = '''\
"""A module."""

from fastapi import APIRouter

router = APIRouter()


@router.get("/x")
def read():
    """The route's description."""
    return 1  # the hub caches it


def helper():
    ...


class Error(Exception):
    pass


def kept():
    # a reason the code cannot say
    return 2  # noqa: S101
'''


def strip_once(path: str, source: str) -> str:
    rules = Rules.of([comments.facts_of(path, source)])
    return strip.apply(source, strip.plan_file(path, source, rules))


def test_the_codemod_deletes_what_a_machine_decides_and_a_second_run_changes_nothing():
    once = strip_once("evo_agents/hub/server/x/routes.py", SOURCE)
    assert re.sub(r"\n{4,}", "\n\n\n", once) == STRIPPED
    assert strip_once("evo_agents/hub/server/x/routes.py", STRIPPED) == STRIPPED


def test_the_codemod_deletes_every_comment_and_docstring_of_a_test_but_its_directives():
    source = 'def test_x():\n    """Says what."""\n    # arrange\n    import os  # noqa: F401\n    assert 1  # why\n'
    assert strip_once("tests/test_x.py", source) == "def test_x():\n    import os  # noqa: F401\n    assert 1\n"


def test_the_codemod_check_mode_writes_nothing(capsys):
    assert strip.main(["--check", "tests/comments.py"]) == 0
    assert "would change 0 files" in capsys.readouterr().out


def test_report_runs_from_the_command_line(capsys):
    assert comments.main(["report", "--json", "tests/comments.py"]) == 0
    assert set(comments.SECTIONS) <= json.loads(capsys.readouterr().out).keys()
