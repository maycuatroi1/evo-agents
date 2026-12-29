from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy", reason="the hub tables need the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub.server import finding_fixes

ROOT = Path(__file__).resolve().parents[2]


def test_the_pull_request_template_names_no_finding_until_a_number_replaces_its_placeholder():
    template = (ROOT / ".github" / "pull_request_template.md").read_text()
    assert "Fixes Curator finding #N" in template.splitlines()
    assert finding_fixes.named([template]) == set()
    assert finding_fixes.named([template.replace("#N", "#618")]) == {618}


def test_the_convention_line_of_the_contributor_docs_is_the_form_the_reader_accepts():
    for name in ("AGENTS.md", "CONTRIBUTING.md"):
        assert "`Fixes Curator finding #N`" in (ROOT / name).read_text()
    assert finding_fixes.named(["What changed\n\nFixes Curator finding #618\n\nTests run"]) == {618}
    assert finding_fixes.named(["[Digital Worker] Curator finding #618: keep a disabled account out"]) == set()
