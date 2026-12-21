from __future__ import annotations

import secrets
from pathlib import Path
from types import SimpleNamespace

import pytest

from evo_agents.hub.cli.docs import prepare
from evo_agents.hub.contract import commands
from tests.hub import live, pg
from tests.hub.contract_keys import assert_json_keys
from tests.hub.test_run_cli import as_json, ok, write_credentials
from tests.hub.test_secrets_cli import run_cli

PROJECT = "evo-agents"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + secrets.token_bytes(64)
GIF = b"GIF89a" + secrets.token_bytes(64)
GUIDE = """# Coordination guide

Read the board.

![The board](shots/board.png "Tasks > Board")

![Again](./shots/board.png 'It says "Done"')
![Odd name](<../other/my board.gif>)
![On the web](https://example.org/x.png)

```markdown
![In code](not/there.png)
```
"""
needs_pg = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)


def test_the_docs_commands_are_in_the_contract():
    printed = commands()
    assert {f"hub docs {verb}" for verb in ("list", "show", "history", "put")} <= set(printed)
    assert (printed["hub docs list"]["json"]["kind"], printed["hub docs list"]["json"]["schema"]) == (
        "array",
        "DocsDocumentSummary",
    )
    assert printed["hub docs show"]["json"]["schema"] == "DocsDocument"
    assert printed["hub docs history"]["json"]["schema"] == "DocsVersion"
    put = printed["hub docs put"]
    assert [p["metavar"] for p in put["positionals"]] == ["FILE"]
    flags = ["--project", "--slug", "--title", "--summary", "--base", "--label", "--folder", "--json"]
    assert [o["flags"][0] for o in put["options"]] == flags
    keys = ["document", "version", "created", "changed", "warnings"]
    assert (put["json"]["schema"], put["json"]["keys"]) == ("DocsSaved", keys)


def files(root: Path) -> Path:
    (root / "doc" / "shots").mkdir(parents=True)
    (root / "other").mkdir()
    (root / "doc" / "shots" / "board.png").write_bytes(PNG)
    (root / "other" / "my board.gif").write_bytes(GIF)
    guide = root / "doc" / "coordination-guide.md"
    guide.write_text(GUIDE, encoding="utf-8")
    return guide


def test_put_names_each_local_image_once_and_leaves_urls_and_code_alone(tmp_path):
    guide = files(tmp_path)
    prepared = prepare(guide, GUIDE)
    assert prepared.title == "Coordination guide" and prepared.missing == []
    assert prepared.files == {
        "shots/board.png": (tmp_path / "doc" / "shots" / "board.png").resolve(),
        "images/my-board.gif": (tmp_path / "other" / "my board.gif").resolve(),
    }
    assert prepared.body.startswith("Read the board.\n")
    assert '![The board](shots/board.png "Tasks > Board")' in prepared.body
    assert """![Again](shots/board.png 'It says "Done"')""" in prepared.body
    assert "![Odd name](images/my-board.gif)" in prepared.body
    assert "![On the web](https://example.org/x.png)" in prepared.body
    assert "![In code](not/there.png)" in prepared.body


def test_put_stops_on_a_missing_image_before_it_sends_anything(monkeypatch, capsys, tmp_path):
    home = write_credentials(tmp_path / "home", "https://hub.example.org", "alice", "evh_unused")
    guide = tmp_path / "guide.md"
    guide.write_text("# Guide\n\n![Gone](shots/gone.png)\n", encoding="utf-8")
    result = run_cli(monkeypatch, capsys, home, "hub", "docs", "put", str(guide), "--project", PROJECT)
    assert result.code == 2 and "shows images that are not there: shots/gone.png" in result.err
    bad = run_cli(monkeypatch, capsys, home, "hub", "docs", "put", str(guide), "--project", PROJECT, "--slug", "Guide!")
    assert bad.code == 2 and "is no slug" in bad.err


if pg.DSN:
    import httpx

    from evo_agents.hub.server.app import create_app
    from tests.hub.test_chats import OPEN_SINKS
    from tests.hub.test_plans import registration
    from tests.hub.test_run_stream import serving


@pytest.fixture
def hub(hub_db, tmp_path, github, s3):
    app = create_app(live.hub_config(hub_db, tmp_path, github, **s3.config()))
    with serving(app) as url, httpx.Client(base_url=url, timeout=10) as client:
        admin = live.bearer(live.sign_in(client, github, live.ADMIN, 302)["token"])
        assert client.put(f"/v1/projects/{PROJECT}", json=registration(OPEN_SINKS), headers=admin).status_code == 200
        homes = {}
        for login, github_id, role in (("owner", 601, "admin"), ("alice", 602, "writer"), ("eve", 603, "reader")):
            token = live.sign_in(client, github, login, github_id)["token"]
            grant = {"role": role, "max_level": "internal"}
            assert (
                client.put(f"/v1/admin/projects/{PROJECT}/grants/{login}", json=grant, headers=admin).status_code == 200
            )
            homes[login] = write_credentials(tmp_path / login, url, login, token)
            if login == "owner":
                enabled = client.post(
                    f"/v1/projects/{PROJECT}/plugins/docs/enable", json={"permissions": []}, headers=live.bearer(token)
                )
                assert enabled.status_code == 200, enabled.text
        yield SimpleNamespace(url=url, homes=homes)


def docs(hub, monkeypatch, capsys, who: str, *args: str) -> SimpleNamespace:
    return run_cli(monkeypatch, capsys, hub.homes[who], "hub", "docs", *args, "--project", PROJECT)


@needs_pg
def test_docs_put_show_and_history_from_the_command_line(hub, monkeypatch, capsys, tmp_path):
    guide = files(tmp_path / "src")
    saved = as_json(docs(hub, monkeypatch, capsys, "alice", "put", str(guide), "--summary", "first", "--json"))
    assert_json_keys("hub docs put", saved)
    assert (saved["created"], saved["changed"], saved["version"]) == (True, True, 1)
    assert saved["document"]["slug"] == "coordination-guide" and saved["document"]["title"] == "Coordination guide"
    again = ok(docs(hub, monkeypatch, capsys, "alice", "put", str(guide)))
    assert again.out == "coordination-guide version 1: unchanged, nothing saved, with 2 image(s).\n"
    guide.write_text(GUIDE + "\nOne more line.\n", encoding="utf-8")
    second = ok(docs(hub, monkeypatch, capsys, "alice", "put", str(guide), "--base", "1"))
    assert second.out == "coordination-guide version 2: saved, with 2 image(s).\n"
    stale = docs(hub, monkeypatch, capsys, "alice", "put", str(guide), "--base", "1", "--title", "Other")
    assert stale.code == 1 and "is at version 2, not 1" in stale.err

    listed = as_json(docs(hub, monkeypatch, capsys, "eve", "list", "--json"))
    assert_json_keys("hub docs list", listed)
    assert [(d["slug"], d["latest_version"]) for d in listed] == [("coordination-guide", 2)]
    printed = ok(docs(hub, monkeypatch, capsys, "eve", "show", "coordination-guide", "--version", "1"))
    assert printed.out.startswith("# Coordination guide\n\nRead the board.\n")
    document = as_json(docs(hub, monkeypatch, capsys, "eve", "show", "coordination-guide", "--json"))
    assert_json_keys("hub docs show", document)
    assert sorted(image["name"] for image in document["shown"]["images"]) == ["images/my-board.gif", "shots/board.png"]
    history = as_json(docs(hub, monkeypatch, capsys, "eve", "history", "coordination-guide", "--json"))
    assert_json_keys("hub docs history", history)
    assert [(v["number"], v["summary"]) for v in history] == [(2, ""), (1, "first")]

    out = tmp_path / "out"
    written = ok(docs(hub, monkeypatch, capsys, "eve", "show", "coordination-guide", "--out", str(out)))
    assert written.out.startswith("Wrote version 2 of coordination-guide to ")
    assert (out / "shots" / "board.png").read_bytes() == PNG
    assert (out / "images" / "my-board.gif").read_bytes() == GIF
    assert (out / "coordination-guide.md").read_text(encoding="utf-8").startswith("# Coordination guide\n\nRead the")
    refused = docs(hub, monkeypatch, capsys, "eve", "put", str(guide))
    assert refused.code == 1 and "writer role" in refused.err


@needs_pg
def test_docs_put_warns_of_a_type_the_project_has_no_ontology_for_and_saves_it(hub, monkeypatch, capsys, tmp_path):
    brief = tmp_path / "lumen-brief.md"
    brief.write_text("---\ntype: Brief\n---\n# Lumen brief\n\nMakers first.\n", encoding="utf-8")
    saved = ok(docs(hub, monkeypatch, capsys, "alice", "put", str(brief)))
    assert saved.out == "lumen-brief version 1: created, with 0 image(s).\n"
    assert saved.err.startswith("warning: type Brief is left out of the graph: project evo-agents has no ontology")
    assert "ontology.yaml with node kind Brief" in saved.err and "`evo-agents hub kg push`" in saved.err
    again = as_json(docs(hub, monkeypatch, capsys, "alice", "put", str(brief), "--json"))
    assert (again["changed"], len(again["warnings"])) == (False, 1)


@needs_pg
def test_docs_put_saves_an_html_file_as_a_page_and_show_gives_it_back(hub, monkeypatch, capsys, tmp_path):
    page = tmp_path / "Lumen Board.html"
    text = "<!doctype html>\n<title>Lumen &amp; board</title>\n<h1>Board</h1>\n<script>draw()</script>\n"
    page.write_text(text, encoding="utf-8")
    saved = as_json(docs(hub, monkeypatch, capsys, "alice", "put", str(page), "--json"))
    assert (saved["created"], saved["document"]["slug"], saved["document"]["format"]) == (True, "lumen-board", "html")
    assert saved["document"]["title"] == "Lumen & board"
    again = ok(docs(hub, monkeypatch, capsys, "alice", "put", str(page)))
    assert again.out == "lumen-board version 1: unchanged, nothing saved, an HTML page.\n"
    assert ok(docs(hub, monkeypatch, capsys, "eve", "show", "lumen-board")).out == text
    out = tmp_path / "out"
    ok(docs(hub, monkeypatch, capsys, "eve", "show", "lumen-board", "--out", str(out)))
    assert (out / "lumen-board.html").read_text(encoding="utf-8") == text and not (out / "lumen-board.md").exists()
    history = as_json(docs(hub, monkeypatch, capsys, "eve", "history", "lumen-board", "--json"))
    assert [(v["number"], v["format"]) for v in history] == [(1, "html")]
