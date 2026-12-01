"""The files of a core plugin (core plugin API 1.9, ``core_plugin_api.service.files``), on a live hub with a fake S3:
northwind-ledger keeps the images of receipts in its own folder of the hub's blob store,
``plugin-files/northwind-ledger/<project>/``, never in a database. Its handle alone names the folder and a name has no
slash, so it reaches no other plugin's folder and no other project's; a project that does not enable it is refused 404;
only PNG, JPEG, WebP and GIF images of at most 10 MiB are kept, and the refusals name the limit. Its page, framed in the
hub's sandbox, reaches the image through the bridge's call of the plugin's route (``X-Evo-Plugin``), which answers the
bytes for a blob: URL its CSP allows, and a member uploads a 5 MB PNG the same way. The web's half of the bridge, which
carries a Blob both ways, is ``web/src/components/plugins/bridge-hub.test.ts``."""

from __future__ import annotations

import hashlib
import secrets

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient

from evo_agents.hub.migrate import migrate
from evo_agents.hub.server import core_plugin_api as hub
from evo_agents.hub.server.app import create_app
from evo_agents.hub.server.credentials.models.sealing import KEY_BYTES
from tests.hub import live
from tests.hub.test_curator import night  # noqa: F401 (a fixture, on this module's web_client)
from tests.hub.test_plans import registration
from tests.hub.test_runs import OWNER, PROJECT
from tests.plugins.test_core_plugin_ledger import ORIGIN, PLUGIN, ROUTES, installed, ledger  # noqa: F401 (fixtures)

FOLDER = f"plugin-files/{PLUGIN}/{PROJECT}/"
OTHER_PROJECT = "lumen-books"
BRIDGE = {"X-Evo-Plugin": PLUGIN}  # what the web's bridge names on every call it makes for the plugin's page

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + secrets.token_bytes(64)
JPEG = b"\xff\xd8\xff\xe0" + secrets.token_bytes(64)
WEBP = b"RIFF" + (76).to_bytes(4, "little") + b"WEBPVP8 " + secrets.token_bytes(64)
GIF = b"GIF89a" + secrets.token_bytes(64)
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


@pytest.fixture
def web_client(hub_db, tmp_path, github, installed, s3):  # noqa: F811
    """A hub with northwind-ledger, its chain of migrations run, and a blob store."""
    assert migrate(hub_db.dsn, only=PLUGIN).plugins[0].after == ("northwind_ledger_0002",)
    changes = {**live.web_changes(github), "secrets_key": secrets.token_bytes(KEY_BYTES), **s3.config()}
    with TestClient(create_app(live.hub_config(hub_db, tmp_path, github, **changes)), base_url=ORIGIN) as client:
        yield client


def other_registration() -> dict:
    """A second project, with a harness and a repo of its own."""
    repo = {"name": "app", "path": "app", "origin": f"https://git.example.org/{OTHER_PROJECT}/app.git"}
    harness = {"name": OTHER_PROJECT, "workspace": "~/ws", "path": f"{OTHER_PROJECT}-harness"}
    return {**registration(), "repos": [repo], "harness": harness}


def png_of(size: int) -> bytes:
    return PNG[:16] + secrets.token_bytes(size - 16)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def on_hub(client, work):
    """``work(context)`` on the hub's portal, with the Context the hub gives a job of the plugin."""
    context = hub.Context(PLUGIN, client.app.state.engine, client.app.state.config)
    return client.portal.call(work, context)


def refused(client, work) -> hub.Refused:
    with pytest.raises(hub.Refused) as caught:
        on_hub(client, work)
    return caught.value


def me() -> hub.Plugin:
    return hub.plugin("northwind_ledger.server")


# Through the plugin's routes, as its page calls them


def test_a_member_uploads_a_5_mb_png_from_the_page_and_the_page_gets_its_bytes_back(ledger, s3):  # noqa: F811
    client, headers = ledger.client, ledger.headers
    screenshot = png_of(5_000_000)
    upload = {**headers["other"], **BRIDGE, "content-type": "image/png"}
    kept = client.post(f"{ROUTES}/receipts", content=screenshot, headers=upload)
    assert kept.status_code == 201, kept.text
    name = f"{sha(screenshot)}.png"
    assert kept.json() == {"name": name, "media_type": "image/png", "size": 5_000_000}
    assert s3.keys("plugin-files/") == [FOLDER + name]
    assert s3.get(FOLDER + name) == screenshot

    listed = client.get(f"{ROUTES}/receipts", headers={**headers["reader"], **BRIDGE})
    assert listed.status_code == 200, listed.text
    assert listed.json() == {"receipts": [{"name": name, "media_type": "image/png", "size": 5_000_000}]}
    shown = client.get(f"{ROUTES}/receipts/{name}", headers={**headers["reader"], **BRIDGE})
    assert shown.status_code == 200 and shown.content == screenshot
    assert shown.headers["content-type"] == "image/png" and shown.headers["x-content-type-options"] == "nosniff"

    # the page that shows it: a sandbox that fetches nothing itself and shows a blob: URL of the bytes the bridge gave
    page = client.get(f"/v1/projects/{PROJECT}/plugins/{PLUGIN}", headers=headers["reader"]).json()["pages"][0]
    policy = client.get(page["url"]).headers["content-security-policy"]
    assert "img-src 'self' data: blob:" in policy and "connect-src 'none'" in policy

    # only a member reaches the plugin's routes, and a page of another plugin none of them
    assert client.get(f"{ROUTES}/receipts/{name}", headers={**headers["stranger"], **BRIDGE}).status_code == 404
    other_page = {**headers["reader"], "X-Evo-Plugin": "lumen-notes"}
    assert client.get(f"{ROUTES}/receipts/{name}", headers=other_page).status_code == 403
    # a reader reads, a writer uploads and deletes
    reader_upload = {**headers["reader"], **BRIDGE, "content-type": "image/png"}
    assert client.post(f"{ROUTES}/receipts", content=PNG, headers=reader_upload).status_code == 403
    assert client.delete(f"{ROUTES}/receipts/{name}", headers={**headers["reader"], **BRIDGE}).status_code == 403
    assert client.delete(f"{ROUTES}/receipts/{name}", headers={**headers["other"], **BRIDGE}).status_code == 200
    assert client.get(f"{ROUTES}/receipts/{name}", headers={**headers["reader"], **BRIDGE}).status_code == 404
    assert s3.keys("plugin-files/") == []


def test_only_images_of_the_four_types_within_10_mib_are_kept_and_a_refusal_names_the_limit(ledger, s3):  # noqa: F811
    client, headers = ledger.client, ledger.headers
    upload = {**headers["other"], **BRIDGE, "content-type": "application/octet-stream"}
    too_large = client.post(f"{ROUTES}/receipts", content=png_of(hub.MAX_FILE_BYTES + 1), headers=upload)
    assert too_large.status_code == 413
    assert "at most 10485760 bytes (10 MiB)" in too_large.json()["message"]
    for data in (SVG, b"%PDF-1.7\n" + secrets.token_bytes(64), b"just text", b""):
        wrong = client.post(f"{ROUTES}/receipts", content=data, headers=upload)
        assert wrong.status_code == 415, data[:8]
        assert "PNG, JPEG, WebP or GIF" in wrong.json()["message"] and "image/gif" in wrong.json()["message"]
    assert s3.keys("plugin-files/") == []
    at_limit = client.post(f"{ROUTES}/receipts", content=png_of(hub.MAX_FILE_BYTES), headers=upload)
    assert at_limit.status_code == 201, at_limit.text
    assert hub.MAX_FILE_BYTES >= 10_000_000 and set(hub.FILE_TYPES) == {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
    }


# Through the API, as a route or a job of the plugin calls it


def test_the_api_keeps_lists_reads_and_deletes_files_by_name_and_type(ledger, s3):  # noqa: F811
    client = ledger.client
    put = hub.put_file
    assert on_hub(client, lambda c: put(c, me(), PROJECT, GIF, name="logo.gif")) == hub.StoredFile(
        "logo.gif", "image/gif", len(GIF)
    )
    by_hash = on_hub(client, lambda c: put(c, me(), PROJECT, WEBP))
    assert by_hash == hub.StoredFile(f"{sha(WEBP)}.webp", "image/webp", len(WEBP))
    assert on_hub(client, lambda c: put(c, me(), PROJECT, WEBP)) == by_hash  # the same bytes keep one file
    assert on_hub(client, lambda c: put(c, me(), PROJECT, JPEG, name="logo.jpeg")).media_type == "image/jpeg"
    mismatch = refused(client, lambda c: put(c, me(), PROJECT, JPEG, name="scan.png"))
    assert mismatch.status_code == 415 and "image/jpeg" in mismatch.detail and ".jpg" in mismatch.detail

    assert [item.name for item in on_hub(client, lambda c: hub.list_files(c, me(), PROJECT))] == [
        f"{sha(WEBP)}.webp",
        "logo.gif",
        "logo.jpeg",
    ]
    assert on_hub(client, lambda c: hub.list_files(c, me(), PROJECT, prefix="logo")) == [
        hub.StoredFile("logo.gif", "image/gif", len(GIF)),
        hub.StoredFile("logo.jpeg", "image/jpeg", len(JPEG)),
    ]
    assert on_hub(client, lambda c: hub.read_file(c, me(), PROJECT, "logo.gif")) == hub.FileContent(
        "logo.gif", "image/gif", GIF
    )
    assert on_hub(client, lambda c: put(c, me(), PROJECT, PNG, name="logo.png")).size == len(PNG)
    replaced = on_hub(client, lambda c: put(c, me(), PROJECT, png_of(200), name="logo.png"))
    assert replaced.size == 200 and len(s3.get(FOLDER + "logo.png") or b"") == 200
    assert on_hub(client, lambda c: hub.delete_file(c, me(), PROJECT, "logo.gif")) is True
    assert on_hub(client, lambda c: hub.delete_file(c, me(), PROJECT, "logo.gif")) is False
    assert on_hub(client, lambda c: hub.read_file(c, me(), PROJECT, "logo.gif")) is None


def test_a_plugin_reaches_only_its_own_folder_of_a_project_that_enables_it(ledger, s3):  # noqa: F811
    client, headers = ledger.client, ledger.headers
    put = hub.put_file
    on_hub(client, lambda c: put(c, me(), PROJECT, PNG, name="receipt.png"))
    s3.put(f"plugin-files/lumen-notes/{PROJECT}/secret.png", PNG)  # another plugin's folder
    s3.put(f"plugin-files/{PLUGIN}/{OTHER_PROJECT}/theirs.png", PNG)  # its folder of another project

    # a name has no slash, so it leaves the folder never; a name no file can have reads as none
    for name in ("../lumen-notes/secret.png", f"../{OTHER_PROJECT}/theirs.png", "a/b.png", ".hidden.png", "x.svg"):
        with pytest.raises(ValueError, match="a plugin's file is named"):
            on_hub(client, lambda c, name=name: put(c, me(), PROJECT, PNG, name=name))
        assert on_hub(client, lambda c, name=name: hub.read_file(c, me(), PROJECT, name)) is None
        assert on_hub(client, lambda c, name=name: hub.delete_file(c, me(), PROJECT, name)) is False
    assert [item.name for item in on_hub(client, lambda c: hub.list_files(c, me(), PROJECT))] == ["receipt.png"]
    with pytest.raises(ValueError, match="comes from plugin"):  # a handle the hub did not issue names no folder
        on_hub(client, lambda c: hub.list_files(c, hub.Plugin("lumen-notes", ()), PROJECT))

    # a project that does not enable the plugin is refused, then its own folder is empty of this project's files
    admin = headers["admin"]
    made = client.put(f"/v1/projects/{OTHER_PROJECT}", json=other_registration(), headers=admin)
    assert made.status_code == 200, made.text
    body = {"role": "admin", "max_level": "internal"}
    assert client.put(f"/v1/admin/projects/{OTHER_PROJECT}/grants/{OWNER}", json=body, headers=admin).status_code == 200
    for work in (
        lambda c: hub.list_files(c, me(), OTHER_PROJECT),
        lambda c: hub.read_file(c, me(), OTHER_PROJECT, "theirs.png"),
        lambda c: put(c, me(), OTHER_PROJECT, PNG),
        lambda c: hub.list_files(c, me(), "no-such-project"),
    ):
        assert refused(client, work).status_code == 404
    enabled = client.post(
        f"/v1/projects/{OTHER_PROJECT}/plugins/{PLUGIN}/enable", json={"permissions": []}, headers=headers["owner"]
    )
    assert enabled.status_code == 200, enabled.text
    assert [item.name for item in on_hub(client, lambda c: hub.list_files(c, me(), OTHER_PROJECT))] == ["theirs.png"]
    assert on_hub(client, lambda c: hub.read_file(c, me(), OTHER_PROJECT, "receipt.png")) is None

    # where the hub is: a route's Request or a job's Context, which needs the hub's engine and blob store
    no_store = hub.Context(PLUGIN, client.app.state.engine)
    with pytest.raises(hub.Refused) as caught:
        client.portal.call(hub.list_files, no_store, me(), PROJECT)
    assert caught.value.status_code == 503
    with pytest.raises(ValueError, match="Request of its route or the Context"):
        client.portal.call(hub.list_files, object(), me(), PROJECT)
