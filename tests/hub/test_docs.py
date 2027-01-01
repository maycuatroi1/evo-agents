from __future__ import annotations

import hashlib
import re
import secrets

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient
from sqlalchemy import select

from evo_agents.hub import outputs
from evo_agents.hub.blobs import gc as blob_gc
from evo_agents.hub.server.app import create_app
from evo_agents.hub.server.docs import images
from evo_agents.hub.server.docs.agent import DEFAULT_PAGE_CHARS
from evo_agents.hub.tables import core as tables
from tests.hub import live
from tests.hub.live import ADMIN, bearer, sql
from tests.hub.test_chats import OPEN_SINKS
from tests.hub.test_mcp import call
from tests.hub.test_plans import registration
from tests.hub.test_plugin_points import rpc, tool_names
from tests.hub.test_runs import PROJECT

BASE = f"/v1/x/docs/{PROJECT}"
GUIDE = f"{BASE}/documents/guide"
MEMBERS = {
    "owner": (701, "admin", "internal"),
    "alice": (702, "writer", "internal"),
    "bao": (703, "writer", "internal"),
    "chi": (704, "writer", "public"),
    "eve": (705, "reader", "internal"),
    "outsider": (706, "reader", "public"),
}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + secrets.token_bytes(64)
GIF = b"GIF89a" + secrets.token_bytes(64)
JPEG = b"\xff\xd8\xff\xe0" + secrets.token_bytes(64)
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
BODY = '# Guide\n\n![The board](shots/board.png "Tasks > Board")\n\nRead the board first.\n'


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def client(hub_db, tmp_path, github, s3):
    config = live.hub_config(hub_db, tmp_path, github, public_url="https://hub.test", **s3.config())
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        yield client


@pytest.fixture
def members(client, github) -> dict:
    headers = {"admin": bearer(live.sign_in(client, github, ADMIN, 302)["token"])}
    registered = client.put(f"/v1/projects/{PROJECT}", json=registration(OPEN_SINKS), headers=headers["admin"])
    assert registered.status_code == 200, registered.text
    for login, (github_id, role, level) in MEMBERS.items():
        headers[login] = bearer(live.sign_in(client, github, login, github_id)["token"])
        grant = {"role": role, "max_level": level}
        granted = client.put(f"/v1/admin/projects/{PROJECT}/grants/{login}", json=grant, headers=headers["admin"])
        assert granted.status_code == 200, granted.text
    return headers


def enable(client, headers) -> None:
    enabled = client.post(f"/v1/projects/{PROJECT}/plugins/docs/enable", json={"permissions": []}, headers=headers)
    assert enabled.status_code == 200, enabled.text


@pytest.fixture
def hub(client, members) -> dict:
    enable(client, members["owner"])
    return members


def upload(client, headers, data: bytes, **extra):
    return client.post(f"{BASE}/images", content=data, headers={**headers, **extra})


def uploaded(client, headers, data: bytes) -> dict:
    answer = upload(client, headers, data)
    assert answer.status_code == 201, answer.text
    return answer.json()


def save(client, headers, path: str = GUIDE, **body):
    return client.put(path, json={"title": "Guide", "body": BODY, **body}, headers=headers)


def saved(client, headers, path: str = GUIDE, **body) -> dict:
    answer = save(client, headers, path, **body)
    assert answer.status_code == 200, answer.text
    return answer.json()


def shown(client, headers, path: str = GUIDE, **params) -> dict:
    answer = client.get(path, params=params, headers=headers)
    assert answer.status_code == 200, answer.text
    return answer.json()


def board(data: bytes = PNG) -> list[dict]:
    return [{"name": "shots/board.png", "sha256": sha(data)}]


def test_docs_answer_404_where_the_feature_is_off_and_enabling_it_turns_them_on(client, members):
    for path in (f"{BASE}/documents", GUIDE):
        assert client.get(path, headers=members["alice"]).status_code == 404
    assert save(client, members["alice"]).status_code == 404
    assert "docs__read" not in tool_names(client, members["alice"])
    enable(client, members["owner"])
    assert client.get(f"{BASE}/documents", headers=members["alice"]).json() == []
    assert "docs__read" in tool_names(client, members["alice"])


def test_a_writer_uploads_images_kept_once_by_their_hash_and_only_images(client, hub, hub_db, s3):
    first = uploaded(client, hub["alice"], PNG)
    assert first == {"sha256": sha(PNG), "media_type": "image/png", "size": len(PNG), "held": False}
    assert uploaded(client, hub["chi"], PNG)["held"] is True
    assert uploaded(client, hub["alice"], GIF)["media_type"] == "image/gif"
    assert uploaded(client, hub["alice"], JPEG)["media_type"] == "image/jpeg"
    assert s3.get(f"blobs/sha256/{sha(PNG)}") == PNG
    i = tables.docs.images
    rows = sql(hub_db, select(i.c.sha256, i.c.media_type).order_by(i.c.media_type))
    assert rows == [(sha(GIF), "image/gif"), (sha(JPEG), "image/jpeg"), (sha(PNG), "image/png")]
    for data in (SVG, b"", b"plain text, not an image"):
        refused = upload(client, hub["alice"], data)
        assert refused.status_code == 422 and "PNG, JPEG, WebP or GIF" in refused.json()["message"], refused.text
    refused = upload(client, hub["eve"], PNG)
    assert refused.status_code == 403 and "writer role" in refused.json()["message"]
    with live.connect(hub_db) as conn:
        assert sha(PNG) in conn.execute(blob_gc._referenced([sha(PNG)])).scalars().all()


def test_an_image_over_the_limit_is_refused_before_anything_is_kept(client, hub, hub_db, monkeypatch):
    monkeypatch.setattr(images, "MAX_IMAGE_BYTES", 64)
    refused = upload(client, hub["alice"], PNG)
    assert refused.status_code == 413 and "at most 64 bytes" in refused.json()["message"], refused.text
    assert sql(hub_db, select(tables.docs.images.c.sha256)) == []


def test_a_save_is_the_next_version_and_one_that_changes_nothing_writes_nothing(client, hub):
    uploaded(client, hub["alice"], PNG)
    first = saved(client, hub["alice"], images=board(), summary="first draft")
    assert (first["created"], first["changed"], first["version"]) == (True, True, 1)
    assert first["document"]["slug"] == "guide" and first["document"]["created_by"] == "alice"
    assert first["document"]["label"]["level"] == "internal"
    again = saved(client, hub["alice"], images=board(), summary="nothing new")
    assert (again["created"], again["changed"], again["version"]) == (False, False, 1)
    second = saved(client, hub["bao"], title="Guide for the board", body=BODY + "\nThen the chat.\n", images=board())
    assert (second["changed"], second["version"], second["document"]["updated_by"]) == (True, 2, "bao")

    doc = shown(client, hub["eve"])
    assert (doc["title"], doc["latest_version"], doc["created_by"], doc["updated_by"]) == (
        "Guide for the board",
        2,
        "alice",
        "bao",
    )
    assert [(v["number"], v["author"], v["summary"]) for v in doc["versions"]] == [
        (2, "bao", ""),
        (1, "alice", "first draft"),
    ]
    assert doc["shown"]["number"] == 2 and doc["shown"]["body"].endswith("Then the chat.\n")
    url = f"{GUIDE}/images/{sha(PNG)}"
    assert doc["shown"]["images"] == [
        {"name": "shots/board.png", "sha256": sha(PNG), "media_type": "image/png", "size": len(PNG), "url": url}
    ]
    old = shown(client, hub["eve"], version=1)["shown"]
    assert (old["number"], old["title"], old["body"]) == (1, "Guide", BODY)
    missing = client.get(GUIDE, params={"version": 3}, headers=hub["eve"])
    assert missing.status_code == 404 and "has no version 3" in missing.json()["message"]
    listed = client.get(f"{GUIDE}/versions", headers=hub["eve"]).json()
    assert [v["number"] for v in listed] == [2, 1]
    assert [d["slug"] for d in client.get(f"{BASE}/documents", headers=hub["eve"]).json()] == ["guide"]


def test_a_save_on_a_stale_version_is_refused_and_images_must_be_the_projects(client, hub):
    uploaded(client, hub["alice"], PNG)
    saved(client, hub["alice"], images=board())
    saved(client, hub["bao"], body="Bao's text", base_version=1)
    stale = save(client, hub["alice"], body="Alice's text", base_version=1)
    assert stale.status_code == 409 and "is at version 2, not 1" in stale.json()["message"], stale.text
    assert shown(client, hub["alice"])["shown"]["body"] == "Bao's text"
    unknown = save(client, hub["alice"], images=board(GIF))
    assert unknown.status_code == 422 and "no image of project" in unknown.json()["message"], unknown.text
    twice = save(client, hub["alice"], images=board() + board())
    assert twice.status_code == 422, twice.text
    for name in ("../secret.png", "/etc/passwd", "shots/.hidden.png", "a b.png"):
        bad = save(client, hub["alice"], images=[{"name": name, "sha256": sha(PNG)}])
        assert bad.status_code == 422, (name, bad.text)
    new = save(client, hub["alice"], f"{BASE}/documents/notes", base_version=1)
    assert new.status_code == 409 and "does not exist" in new.json()["message"]
    taken = save(client, hub["alice"], base_version=0)
    assert taken.status_code == 409 and "exists already" in taken.json()["message"], taken.text
    assert saved(client, hub["alice"], f"{BASE}/documents/notes", base_version=0)["created"] is True
    reader = save(client, hub["eve"], f"{BASE}/documents/notes")
    assert reader.status_code == 403 and "writer role" in reader.json()["message"]


def test_the_hub_serves_an_image_a_version_shows_to_the_documents_readers_alone(client, hub):
    uploaded(client, hub["alice"], PNG)
    uploaded(client, hub["alice"], GIF)
    saved(client, hub["alice"], images=board())
    url = f"{GUIDE}/images/{sha(PNG)}"
    served = client.get(url, headers=hub["eve"])
    assert served.status_code == 200 and served.content == PNG
    assert served.headers["content-type"] == "image/png"
    assert served.headers["etag"] == f'"{sha(PNG)}"'
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["cross-origin-resource-policy"] == "same-origin"
    assert served.headers["content-security-policy"] == "default-src 'none'; sandbox"
    kept = client.get(url, headers={**hub["eve"], "If-None-Match": f'"{sha(PNG)}"'})
    assert kept.status_code == 304 and kept.content == b""
    other = client.get(f"{GUIDE}/images/{sha(GIF)}", headers=hub["eve"])
    assert other.status_code == 404 and "no version of document guide shows" in other.json()["message"]
    for path in (GUIDE, url, f"{GUIDE}/versions"):
        hidden = client.get(path, headers=hub["outsider"])
        assert hidden.status_code == 404 and "no document guide" in hidden.json()["message"], path
    assert client.get(f"{BASE}/documents", headers=hub["outsider"]).json() == []
    assert client.get(url).status_code == 401


def test_an_admin_gives_a_new_document_its_label_and_a_writer_cannot_make_one_they_cannot_read(client, hub):
    refused = save(client, hub["alice"], f"{BASE}/documents/open", label={"level": "public"})
    assert refused.status_code == 403 and "only an admin" in refused.json()["message"], refused.text
    made = saved(client, hub["owner"], f"{BASE}/documents/open", label={"level": "public"})
    assert made["document"]["label"]["level"] == "public"
    assert [d["slug"] for d in client.get(f"{BASE}/documents", headers=hub["outsider"]).json()] == ["open"]
    edited = saved(client, hub["chi"], f"{BASE}/documents/open", body="Chi edits what she reads")
    assert (edited["version"], edited["document"]["label"]["level"]) == (2, "public")
    relabel = save(client, hub["owner"], f"{BASE}/documents/open", body="x", label={"level": "internal"})
    assert relabel.status_code == 422 and "label was given when it was created" in relabel.json()["message"]
    blind = save(client, hub["chi"], f"{BASE}/documents/internal-note")
    assert blind.status_code == 422 and "your grant does not read" in blind.json()["message"], blind.text


def test_docs_read_lists_the_documents_and_reads_a_version_as_markdown(client, hub):
    uploaded(client, hub["alice"], PNG)
    saved(client, hub["alice"], images=board())
    saved(client, hub["alice"], body="Second text", images=[])
    listing = rpc(client, hub["eve"], call(9, "docs__read", {}))
    assert not listing["isError"]
    assert listing["content"][0]["text"] == (f"The documents of project {PROJECT}:\n- guide: Guide; version 2 by alice")
    first = rpc(client, hub["eve"], call(9, "docs__read", {"document": "guide", "version": 1}))["content"][0]["text"]
    assert first.startswith("guide: Guide\nVersion 1 of 2, by alice, ")
    assert "Images it shows: shots/board.png (image/png)" in first and first.endswith(BODY)
    latest = rpc(client, hub["eve"], call(9, "docs__read", {"document": "guide"}))["content"][0]["text"]
    assert latest.endswith("\n\nSecond text") and "Images it shows" not in latest
    hidden = rpc(client, hub["outsider"], call(9, "docs__read", {"document": "guide"}))
    assert hidden["isError"] and "no document guide" in hidden["content"][0]["text"]


PAGE = "<!doctype html><title>Board page</title><h1>Board</h1><script>document.body.append('ran')</script>\n"


def test_an_html_version_is_a_page_the_hub_serves_in_a_sandbox_to_the_documents_readers(client, hub):
    first = saved(client, hub["alice"], body=PAGE, format="html", title="Board page")
    assert (first["version"], first["document"]["format"]) == (1, "html")
    doc = shown(client, hub["eve"])
    assert (doc["format"], doc["shown"]["format"], doc["shown"]["body"]) == ("html", "html", PAGE)
    assert doc["shown"]["images"] == [] and doc["shown"]["page_url"] == f"{GUIDE}/page?version=1"
    page = client.get(doc["shown"]["page_url"], headers=hub["eve"])
    assert page.status_code == 200 and page.text == PAGE
    policy = page.headers["content-security-policy"]
    assert page.headers["content-type"] == "text/html; charset=utf-8"
    assert policy == outputs.INTERACTIVE_POLICY
    assert "sandbox allow-scripts" in policy and "allow-same-origin" not in policy and "connect-src 'none'" in policy
    assert page.headers["x-content-type-options"] == "nosniff"
    assert (page.headers["cache-control"], page.headers["referrer-policy"]) == ("private, no-cache", "no-referrer")
    assert client.get(doc["shown"]["page_url"], headers=hub["outsider"]).status_code == 404

    assert saved(client, hub["alice"], body=PAGE, format="html", title="Board page")["changed"] is False
    markdown = saved(client, hub["alice"], body=PAGE, title="Board page")
    assert (markdown["changed"], markdown["version"], markdown["document"]["format"]) == (True, 2, "markdown")
    latest = shown(client, hub["eve"])["shown"]
    assert latest["format"] == "markdown" and latest["page_url"] is None
    refused = client.get(f"{GUIDE}/page", headers=hub["eve"])
    assert refused.status_code == 404 and "is Markdown, not a page" in refused.json()["message"], refused.text
    assert client.get(f"{GUIDE}/page", params={"version": 1}, headers=hub["eve"]).text == PAGE
    versions = client.get(f"{GUIDE}/versions", headers=hub["eve"]).json()
    assert [(version["number"], version["format"]) for version in versions] == [(2, "markdown"), (1, "html")]


def test_an_html_version_shows_no_image_of_the_project_and_the_formats_are_two(client, hub):
    uploaded(client, hub["alice"], PNG)
    refused = save(client, hub["alice"], body=PAGE, format="html", images=board())
    assert refused.status_code == 422 and "shows no image of project" in refused.json()["message"], refused.text
    assert client.get(GUIDE, headers=hub["eve"]).status_code == 404
    assert save(client, hub["alice"], body=PAGE, format="pdf").status_code == 422


def test_docs_read_gives_an_html_versions_source(client, hub):
    saved(client, hub["alice"], body=PAGE, format="html", title="Board page")
    text = rpc(client, hub["eve"], call(9, "docs__read", {"document": "guide"}))["content"][0]["text"]
    assert text.startswith("guide: Board page\nVersion 1 of 1, by alice, ")
    assert "An HTML page, which the hub's web shows in a sandboxed frame" in text and text.endswith(PAGE)


def page_of(client, headers, **arguments) -> dict:
    return rpc(client, headers, call(9, "docs__read", {"document": "guide", **arguments}))


def body_of(answer: dict) -> str:
    return answer["content"][0]["text"].split("\n\n", 1)[1]


def read_pages(client, headers, version: int, size: int) -> tuple[str, int]:
    pages, offset = [], 0
    while True:
        answer = page_of(client, headers, version=version, offset=offset, max_chars=size)
        assert not answer["isError"], answer
        text = answer["content"][0]["text"]
        pages.append(text.split("\n\n", 1)[1])
        offset += size
        if "That is the end of the version." in text:
            return "".join(pages), len(pages)


def test_docs_read_pages_a_version_by_code_points_and_the_pages_restore_the_body(client, hub):
    text = "é" * 7 + "日本語" + "🙂" * 5 + "a\r\nb" + "x" * 40
    saved(client, hub["alice"], body=text)
    first = page_of(client, hub["eve"], offset=0, max_chars=10)["content"][0]["text"]
    assert first.startswith("guide: Guide\nVersion 1 of 1, by alice, ")
    assert f"Characters 0 to 10 of {len(text)}, counted in Unicode code points." in first
    assert "read version 1 with offset 10" in first and first.endswith("\n\n" + text[:10])
    restored, count = read_pages(client, hub["eve"], 1, 7)
    assert restored == text and count == -(-len(text) // 7)
    middle = page_of(client, hub["eve"], version=1, offset=10, max_chars=5)
    assert body_of(middle) == "🙂" * 5
    tail = page_of(client, hub["eve"], version=1, offset=len(text) - 3)
    assert body_of(tail) == text[-3:] and "That is the end of the version." in tail["content"][0]["text"]
    head = page_of(client, hub["eve"], max_chars=4)
    assert body_of(head) == text[:4]


def test_docs_read_pages_one_very_long_line_and_an_empty_body(client, hub):
    line = "ab" * 60000
    saved(client, hub["alice"], body=line)
    restored, count = read_pages(client, hub["eve"], 1, 50000)
    assert restored == line and count == 3
    saved(client, hub["alice"], body="")
    empty = page_of(client, hub["eve"], offset=0, max_chars=5)
    assert not empty["isError"] and "Characters 0 to 0 of 0," in empty["content"][0]["text"]
    assert body_of(empty) == ""
    assert page_of(client, hub["eve"], version=2, offset=1)["isError"]


def test_docs_read_range_ends_at_the_length_and_refuses_an_offset_past_it(client, hub):
    saved(client, hub["alice"], body="12345")
    at_end = page_of(client, hub["eve"], version=1, offset=5, max_chars=3)
    assert not at_end["isError"] and "Characters 5 to 5 of 5," in at_end["content"][0]["text"]
    assert body_of(at_end) == "" and "end of the version" in at_end["content"][0]["text"]
    exact = page_of(client, hub["eve"], version=1, offset=2, max_chars=3)["content"][0]["text"]
    assert "Characters 2 to 5 of 5" in exact and "end of the version" in exact and exact.endswith("\n\n345")
    past = page_of(client, hub["eve"], version=1, offset=6)
    assert (
        past["isError"]
        and "offset 6 is past the end of version 1, which has 5 characters" in past["content"][0]["text"]
    )


def test_docs_read_range_stays_on_the_version_the_caller_pins_while_the_latest_changes(client, hub):
    saved(client, hub["alice"], body="one two three four")
    first = page_of(client, hub["eve"], offset=0, max_chars=7)["content"][0]["text"]
    assert "read version 1 with offset 7" in first
    saved(client, hub["alice"], body="NEW BODY, longer than the first one by far")
    second = page_of(client, hub["eve"], version=1, offset=7, max_chars=20)["content"][0]["text"]
    assert second.startswith("guide: Guide\nVersion 1 of 2, by alice, ") and second.endswith("\n\n three four")
    unpinned = page_of(client, hub["eve"], offset=0, max_chars=3)["content"][0]["text"]
    assert "Version 2 of 2" in unpinned and "read version 2 with offset 3" in unpinned
    old = page_of(client, hub["eve"], version=1, offset=0)
    assert body_of(old) == "one two three four"


def test_docs_read_offset_above_zero_needs_a_version_so_pages_never_mix_versions(client, hub):
    saved(client, hub["alice"], body="AAAABBBB")
    first = page_of(client, hub["eve"], max_chars=4)["content"][0]["text"]
    assert first.endswith("\n\nAAAA") and "read version 1 with offset 4" in first
    saved(client, hub["alice"], body="CCCCDDDD")
    unpinned = page_of(client, hub["eve"], offset=4, max_chars=4)
    assert unpinned["isError"] and "offset above 0 needs version" in unpinned["content"][0]["text"]
    assert page_of(client, hub["eve"], offset=4)["isError"]
    assert body_of(page_of(client, hub["eve"], version=1, offset=4, max_chars=4)) == "BBBB"
    assert body_of(page_of(client, hub["eve"], offset=0, max_chars=4)) == "CCCC"
    assert body_of(page_of(client, hub["eve"])) == "CCCCDDDD"


@pytest.mark.parametrize(
    "arguments",
    [
        {"offset": -1},
        {"max_chars": 0},
        {"max_chars": -5},
        {"offset": 1.5},
        {"max_chars": "10"},
        {"offset": True},
        {"max_chars": 2.0},
    ],
)
def test_docs_read_refuses_range_parameters_that_are_not_counts(client, hub, arguments):
    saved(client, hub["alice"], body="12345")
    answer = page_of(client, hub["eve"], **arguments)
    assert answer["isError"], answer


def test_docs_read_without_a_range_returns_a_bounded_first_page_of_a_long_document(client, hub):
    long = "xy" * DEFAULT_PAGE_CHARS
    saved(client, hub["alice"], body=long)
    first = page_of(client, hub["eve"])
    text = first["content"][0]["text"]
    assert not first["isError"] and body_of(first) == long[:DEFAULT_PAGE_CHARS]
    assert f"Characters 0 to {DEFAULT_PAGE_CHARS} of {len(long)}," in text
    assert f"read version 1 with offset {DEFAULT_PAGE_CHARS}" in text
    rest = page_of(client, hub["eve"], version=1, offset=DEFAULT_PAGE_CHARS)
    assert body_of(first) + body_of(rest) == long
    assert "That is the end of the version." in rest["content"][0]["text"]
    assert body_of(page_of(client, hub["eve"], max_chars=len(long))) == long


def test_docs_read_without_a_range_returns_a_short_document_whole_without_a_continuation_line(client, hub):
    for body in ("short body", "z" * DEFAULT_PAGE_CHARS):
        saved(client, hub["alice"], body=body)
        answer = page_of(client, hub["eve"])
        assert body_of(answer) == body
        assert "Characters" not in answer["content"][0]["text"] and "offset" not in answer["content"][0]["text"]


def test_docs_http_show_still_returns_the_whole_long_body(client, hub):
    long = "xy" * DEFAULT_PAGE_CHARS
    saved(client, hub["alice"], body=long)
    assert shown(client, hub["eve"])["shown"]["body"] == long


def test_docs_read_range_without_a_document_is_refused(client, hub):
    saved(client, hub["alice"])
    for arguments in ({"offset": 1}, {"max_chars": 5}, {"offset": 0, "max_chars": 5}):
        answer = rpc(client, hub["eve"], call(9, "docs__read", arguments))
        assert answer["isError"] and "name the document" in answer["content"][0]["text"], answer


def test_docs_read_range_answers_a_reader_who_cannot_see_the_document_as_before(client, hub):
    saved(client, hub["alice"], body="secret text of the guide")
    plain = rpc(client, hub["outsider"], call(9, "docs__read", {"document": "guide"}))
    ranged = page_of(client, hub["outsider"], offset=0, max_chars=5)
    missing = page_of(client, hub["outsider"], document="nothing", offset=0, max_chars=5)
    assert ranged == plain and plain["isError"]
    assert "secret" not in ranged["content"][0]["text"]
    assert missing["isError"] and "no document nothing" in missing["content"][0]["text"]
    past = page_of(client, hub["outsider"], offset=999)
    assert past == plain
    assert page_of(client, hub["outsider"], version=1, offset=999) == plain


def test_docs_read_range_keeps_the_header_lines_of_html_pages(client, hub):
    saved(client, hub["alice"], body=PAGE, format="html", title="Board page")
    text = page_of(client, hub["eve"], offset=0, max_chars=15)["content"][0]["text"]
    assert "An HTML page, which the hub's web shows in a sandboxed frame" in text
    assert text.endswith("\n\n" + PAGE[:15])


FOLDERS = f"{BASE}/folders"


def browsed(client, headers, **params) -> dict:
    answer = client.get(FOLDERS, params=params, headers=headers)
    assert answer.status_code == 200, answer.text
    return answer.json()


def slugs(page: dict) -> list[str]:
    return [doc["slug"] for doc in page["documents"]]


def put(client, headers, slug: str, folder: str | None = None, **body) -> dict:
    extra = {} if folder is None else {"folder": folder}
    return saved(client, headers, f"{BASE}/documents/{slug}", title=body.pop("title", slug), **extra, **body)


def test_the_top_lists_its_folders_with_their_counts_and_only_the_documents_outside_them(client, hub):
    put(client, hub["alice"], "readme")
    for number in range(1, 4):
        put(client, hub["alice"], f"qa-round-{number}", folder="QA rounds")
    put(client, hub["alice"], "deep", folder="QA rounds/2026-12")
    put(client, hub["alice"], "plan", folder="  Plans ")
    top = browsed(client, hub["eve"])
    assert slugs(top) == ["readme"] and top["total"] == 1 and top["folder"] == "" and top["next_cursor"] is None
    assert [(f["path"], f["name"], f["documents"]) for f in top["folders"]] == [
        ("Plans", "Plans", 1),
        ("QA rounds", "QA rounds", 4),
    ]
    qa = browsed(client, hub["eve"], folder="QA rounds")
    assert slugs(qa) == ["qa-round-3", "qa-round-2", "qa-round-1"] and qa["total"] == 3
    assert [(f["path"], f["documents"]) for f in qa["folders"]] == [("QA rounds/2026-12", 1)]
    assert slugs(browsed(client, hub["eve"], folder="QA rounds/2026-12")) == ["deep"]
    listed = {d["slug"]: d["folder"] for d in client.get(f"{BASE}/documents", headers=hub["eve"]).json()}
    assert listed["readme"] is None and listed["deep"] == "QA rounds/2026-12" and listed["plan"] == "Plans"


def test_pages_follow_the_cursor_newest_first_without_repeating_or_skipping(client, hub):
    for number in range(1, 8):
        put(client, hub["alice"], f"round-{number}", folder="QA rounds")
    seen, cursor, pages = [], None, 0
    while True:
        params = {"folder": "QA rounds", "limit": 3} | ({"cursor": cursor} if cursor else {})
        page = browsed(client, hub["eve"], **params)
        assert page["total"] == 7
        assert page["folders"] == [] or cursor is None
        seen += slugs(page)
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert pages == 3 and seen == [f"round-{number}" for number in range(7, 0, -1)]
    bad = client.get(FOLDERS, params={"cursor": "not-a-cursor"}, headers=hub["eve"])
    assert bad.status_code == 422 and "cursor" in bad.json()["message"], bad.text


def test_a_search_finds_titles_and_slugs_in_the_folder_and_every_folder_under_it(client, hub):
    put(client, hub["alice"], "top-note", title="Vòng QA ghi chú")
    put(client, hub["alice"], "agent-qa-round-12", folder="QA rounds", title="Vòng QA 12: 3/3 đạt")
    put(client, hub["alice"], "agent-qa-round-120", folder="QA rounds/old", title="Vòng QA 120: 1/2 đạt")
    put(client, hub["alice"], "other", folder="Plans", title="Plan 100%")
    everywhere = browsed(client, hub["eve"], q="vòng qa")
    assert sorted(slugs(everywhere)) == ["agent-qa-round-12", "agent-qa-round-120", "top-note"]
    assert everywhere["folders"] == [] and everywhere["total"] == 3
    assert sorted(slugs(browsed(client, hub["eve"], folder="QA rounds", q="round-12"))) == [
        "agent-qa-round-12",
        "agent-qa-round-120",
    ]
    assert slugs(browsed(client, hub["eve"], q="100%")) == ["other"]
    assert slugs(browsed(client, hub["eve"], q="_")) == []


def test_a_folder_shows_only_what_the_reader_may_read_and_archived_ones_on_request(client, hub):
    saved(client, hub["owner"], f"{BASE}/documents/open", label={"level": "public"}, folder="Shared")
    put(client, hub["alice"], "secret", folder="Shared")
    put(client, hub["alice"], "hidden-folder-doc", folder="Internal")
    outsider = browsed(client, hub["outsider"])
    assert [(f["path"], f["documents"]) for f in outsider["folders"]] == [("Shared", 1)]
    assert slugs(browsed(client, hub["outsider"], folder="Shared")) == ["open"]
    assert browsed(client, hub["outsider"], folder="Internal") == {
        "folder": "Internal",
        "folders": [],
        "documents": [],
        "total": 0,
        "next_cursor": None,
    }
    archived = client.post(f"{BASE}/documents/secret/archive", headers=hub["owner"])
    assert archived.status_code == 200, archived.text
    assert slugs(browsed(client, hub["eve"], folder="Shared")) == ["open"]
    assert sorted(slugs(browsed(client, hub["eve"], folder="Shared", all=True))) == ["open", "secret"]


def test_a_save_moves_a_document_between_folders_without_a_new_version(client, hub):
    first = put(client, hub["alice"], "guide", folder="Guides")
    assert (first["version"], first["document"]["folder"]) == (1, "Guides")
    kept = put(client, hub["alice"], "guide", body="next")
    assert (kept["version"], kept["document"]["folder"]) == (2, "Guides")
    moved = put(client, hub["alice"], "guide", folder="Archive/2026", body="next")
    assert (moved["version"], moved["changed"], moved["document"]["folder"]) == (2, False, "Archive/2026")
    top = put(client, hub["alice"], "guide", folder="", body="next")
    assert top["document"]["folder"] is None
    assert slugs(browsed(client, hub["eve"])) == ["guide"]


@pytest.mark.parametrize("folder", ["a//b", "/", "a/b/c/d/e", "x" * 201, "bad\u0007name"])
def test_a_folder_path_is_names_joined_by_slashes_within_limits(client, hub, folder):
    refused = save(client, hub["alice"], f"{BASE}/documents/guide", folder=folder)
    assert refused.status_code == 422, refused.text
    listed = client.get(FOLDERS, params={"folder": folder}, headers=hub["eve"])
    assert listed.status_code == 422, listed.text


def follow_the_hint(client, headers, first: dict) -> tuple[str, int]:
    text, pages = first["content"][0]["text"], 1
    body = body_of(first)
    while "That is the end of the version." not in text:
        found = re.search(r"read version (\d+) with offset (\d+) and max_chars (\d+):", text)
        assert found, text
        version, offset, size = map(int, found.groups())
        answer = page_of(client, headers, version=version, offset=offset, max_chars=size)
        assert not answer["isError"], answer
        text = answer["content"][0]["text"]
        assert len(body_of(answer)) <= size
        body += body_of(answer)
        pages += 1
    return body, pages


@pytest.mark.parametrize(
    ("body", "arguments", "pages"),
    [
        ("ab" * 20000 + "c", {}, 3),
        ("x" * 95, {"max_chars": 30}, 4),
        ("ab" * 60000, {"max_chars": 50000}, 3),
        ("é日本語🙂\r\n" * 12000, {}, 5),
    ],
)
def test_docs_read_following_only_the_hint_joins_the_body_exactly(client, hub, body, arguments, pages):
    saved(client, hub["alice"], body=body)
    joined, count = follow_the_hint(client, hub["eve"], page_of(client, hub["eve"], **arguments))
    assert joined == body and count == pages


def test_docs_read_hint_names_the_default_page_size_and_the_callers_own(client, hub):
    saved(client, hub["alice"], body="q" * 50000)
    default = page_of(client, hub["eve"])["content"][0]["text"]
    assert f"offset {DEFAULT_PAGE_CHARS} and max_chars {DEFAULT_PAGE_CHARS}:" in default
    own = page_of(client, hub["eve"], max_chars=7)["content"][0]["text"]
    assert "offset 7 and max_chars 7:" in own
    ranged = page_of(client, hub["eve"], version=1, offset=3, max_chars=9)["content"][0]["text"]
    assert "offset 12 and max_chars 9:" in ranged
    tail = page_of(client, hub["eve"], version=1, offset=100)
    assert body_of(tail) == "q" * 49900 and "max_chars" not in tail["content"][0]["text"]


def test_docs_read_hint_stays_on_the_old_version_when_a_new_one_is_saved_between_pages(client, hub):
    saved(client, hub["alice"], body="o" * 45)
    first = page_of(client, hub["eve"], max_chars=20)
    saved(client, hub["alice"], body="N" * 90)
    joined, count = follow_the_hint(client, hub["eve"], first)
    assert joined == "o" * 45 and count == 3


def test_docs_read_with_a_guessed_key_names_the_keys_it_accepts(client, hub):
    answer = rpc(client, hub["eve"], call(9, "docs__read", {"file_path": "guide"}))
    text = answer["content"][0]["text"]
    assert answer["isError"] and text.startswith("error: bad arguments for docs__read: "), text
    assert "accepted keys: " in text and "document" in text.split("accepted keys: ")[1], text
