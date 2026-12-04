"""The credentials of ``evo-agents hub ...`` (``evo_agents.hub.client``): EVO_HUB_TOKEN and EVO_HUB_URL, both set, come
before the login of ~/.evo/hub and of $EVO_HUB_HOME, as the worker daemon sets them for the agent of a run that runs as
its owner (plan owner-run-access, step 2, criterion a1); one of them alone, or a blank one, leaves the login on disk as
it was. The pair never reaches /mcp inside a run, where the run keeps its worker token's scope, and ``hub logout``
leaves the pair and the login on disk alone. Inside a harness whose harness.yaml names hub.url, the login of exactly
that URL, after the pair and $EVO_HUB_HOME, and a second ``hub login --url`` keeps the first login (plan
customer-hub-ops-from-cli, step 1). No hub runs here: requests go to a stand-in for ``client._send``."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from evo_agents.cli import main
from evo_agents.hub import client as hub_client
from evo_agents.hub.cli import session as cli_client
from evo_agents.hub.client import (
    TOKEN_VARIABLE,
    URL_VARIABLE,
    HubError,
    NotSignedIn,
    credentials_in,
    env_credentials,
    load_credentials,
    saved_credentials,
)
from evo_agents.hub.mcp import proxy as mcp_proxy

RUN_TOKEN = "evr_" + "R" * 43
MACHINE_TOKEN = "evh_" + "M" * 43
OTHER_TOKEN = "evh_" + "O" * 43
OWNER = "northwind-owner"
NORTHWIND = "https://agents.northwind.example"
NORTHWIND_TOKEN = "evh_" + "N" * 43


def sign_in(directory: Path, url: str, login: str, token: str) -> Path:
    """A login directory as `hub login` leaves it."""
    directory.mkdir(parents=True, mode=0o700)
    (directory / "token").write_text(token + "\n", encoding="utf-8")
    (directory / "config.json").write_text(json.dumps({"url": url, "login": login}), encoding="utf-8")
    for name in ("token", "config.json"):
        os.chmod(directory / name, 0o600)
    return directory


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    """A HOME whose ~/.evo/hub holds the login of another member, on another hub."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    sign_in(tmp_path / "home" / ".evo" / "hub", "https://hub.lumen.example", "lumen-dev", MACHINE_TOKEN)
    return tmp_path / "home"


def pair(monkeypatch, token: str = RUN_TOKEN, url: str = "https://hub.northwind.example/") -> None:
    monkeypatch.setenv(TOKEN_VARIABLE, token)
    monkeypatch.setenv(URL_VARIABLE, url)


class StandIn:
    """``client._send`` answering GET /v1/auth/whoami as the hub answers a run's token, noting each request."""

    def __init__(self):
        self.requests: list[tuple[str, str, dict]] = []

    def __call__(self, method, url, headers, data, timeout):
        self.requests.append((method, url, dict(headers)))
        if url.endswith("/v1/auth/whoami"):
            token = {"id": 12, "kind": "run", "host": "run:320", "expires_at": "2026-10-28T09:00:00+00:00"}
            body = {"login": OWNER, "admin": False, "token": token, "grants": []}
            return 200, json.dumps(body).encode()
        return 404, json.dumps({"error": "not_found", "message": "no such route"}).encode()


def cli(capsys, *args: str) -> SimpleNamespace:
    code = main(list(args))
    out, err = capsys.readouterr()
    return SimpleNamespace(code=code, out=out, err=err)


def test_the_pair_comes_before_the_login_of_home_and_of_evo_hub_home(home, tmp_path, monkeypatch):
    pair(monkeypatch)
    credentials = load_credentials()
    assert (credentials.url, credentials.login, credentials.token) == ("https://hub.northwind.example", "", RUN_TOKEN)
    assert credentials.from_env and credentials.run is None
    assert saved_credentials().token == MACHINE_TOKEN, "the login on disk is still there, untouched"
    other = sign_in(tmp_path / "hub-other", "https://hub.other.example", "other-dev", OTHER_TOKEN)
    monkeypatch.setenv("EVO_HUB_HOME", str(other))
    assert load_credentials().token == RUN_TOKEN, "before $EVO_HUB_HOME too"
    assert saved_credentials().token == OTHER_TOKEN
    assert RUN_TOKEN not in repr(credentials) and TOKEN_VARIABLE in repr(credentials)


@pytest.mark.parametrize(
    ("token", "url"),
    [
        (RUN_TOKEN, None),
        (None, "https://hub.northwind.example"),
        ("  ", "https://hub.northwind.example"),
        (RUN_TOKEN, ""),
    ],
)
def test_one_of_the_pair_or_a_blank_one_leaves_the_login_on_disk(home, monkeypatch, token, url):
    for name, value in ((TOKEN_VARIABLE, token), (URL_VARIABLE, url)):
        if value is not None:
            monkeypatch.setenv(name, value)
    assert env_credentials() is None
    credentials = load_credentials()
    assert (credentials.token, credentials.login, credentials.from_env) == (MACHINE_TOKEN, "lumen-dev", False)


def test_without_the_pair_or_a_login_a_command_is_not_signed_in(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "nobody"))
    with pytest.raises(NotSignedIn):
        load_credentials()
    pair(monkeypatch)
    assert load_credentials().token == RUN_TOKEN, "the pair needs no login on disk at all"


def test_the_pairs_url_must_be_https_or_loopback(home, monkeypatch):
    pair(monkeypatch, url="http://hub.northwind.example")
    with pytest.raises(HubError, match=f"{URL_VARIABLE} must use https"):
        load_credentials()
    pair(monkeypatch, url="http://127.0.0.1:8000")
    assert load_credentials().url == "http://127.0.0.1:8000"


def test_hub_whoami_with_the_pair_sends_its_token_to_its_hub_and_prints_the_owner(home, monkeypatch, capsys):
    stand_in = StandIn()
    monkeypatch.setattr(hub_client, "_send", stand_in)
    pair(monkeypatch)
    shown = cli(capsys, "hub", "whoami")
    assert shown.code == 0, shown.err
    assert shown.out.splitlines()[:2] == [
        f"{OWNER} on https://hub.northwind.example",
        "token 12: run on run:320, expires 2026-10-28 09:00",
    ]
    ((method, url, headers),) = stand_in.requests
    assert (method, url) == ("GET", "https://hub.northwind.example/v1/auth/whoami")
    assert headers["Authorization"] == f"Bearer {RUN_TOKEN}"
    printed = cli(capsys, "hub", "whoami", "--json")
    assert json.loads(printed.out)["url"] == "https://hub.northwind.example"
    assert RUN_TOKEN not in printed.out + shown.out


def test_logout_with_the_pair_touches_neither_the_pair_nor_the_login_on_disk(home, monkeypatch, capsys):
    stand_in = StandIn()
    monkeypatch.setattr(hub_client, "_send", stand_in)
    pair(monkeypatch)
    refused = cli(capsys, "hub", "logout", "--force")
    assert refused.code == 1
    assert f"{TOKEN_VARIABLE} and {URL_VARIABLE}" in refused.err and "unset them" in refused.err
    assert stand_in.requests == [], "nothing was sent: a run's token may not sign out"
    assert (home / ".evo" / "hub" / "token").read_text(encoding="utf-8").strip() == MACHINE_TOKEN


def test_login_with_the_pair_set_says_that_commands_go_on_using_it(home, monkeypatch, capsys):
    monkeypatch.setattr(cli_client, "login", lambda url: {"login": "lumen-dev", "admin": False})
    pair(monkeypatch)
    signed = cli(capsys, "hub", "login", "--url", "https://hub.lumen.example")
    assert signed.code == 0, signed.err
    assert f"note: {TOKEN_VARIABLE} and {URL_VARIABLE} are set" in signed.out


def test_inside_a_run_mcp_never_takes_the_pair_and_outside_it_does(home, tmp_path, monkeypatch):
    pair(monkeypatch)
    monkeypatch.setenv("EVO_WORKER_HOME", str(tmp_path / "no-worker-here"))
    monkeypatch.setenv("EVO_RUN_ID", "320")
    inside = mcp_proxy.session_credentials()
    assert (inside.token, inside.from_env) == (MACHINE_TOKEN, False), "/mcp keeps the run's scope, never its token"
    monkeypatch.delenv("EVO_RUN_ID")
    assert mcp_proxy.session_credentials().token == RUN_TOKEN


def harness(root: Path, url: str | None) -> Path:
    """A harness at ``root`` whose harness.yaml names hub.url ``url`` (none when None), with a directory inside it."""
    hub = "hub:\n  project: northwind\n" + (f"  url: {url}\n" if url else "")
    root.mkdir(parents=True)
    (root / "harness.yaml").write_text(f"name: northwind\nversion: 1\n{hub}", encoding="utf-8")
    (root / "docs").mkdir()
    return root / "docs"


def test_harness_hub_url_picks_its_login(home, tmp_path, monkeypatch, capsys):
    sign_in(home / ".evo" / "hub-agents.northwind.example", NORTHWIND, "northwind-dev", NORTHWIND_TOKEN)
    inside = harness(tmp_path / "northwind", NORTHWIND + "/")
    monkeypatch.chdir(inside)
    credentials = load_credentials()
    assert (credentials.url, credentials.login, credentials.token) == (NORTHWIND, "northwind-dev", NORTHWIND_TOKEN)
    assert "hub.url of" in credentials.source and "harness.yaml" in credentials.source
    assert hub_client.hub_dir() == home / ".evo" / "hub-agents.northwind.example"
    assert mcp_proxy.session_credentials().token == NORTHWIND_TOKEN, "the MCP proxy signs in the same way"

    stand_in = StandIn()
    monkeypatch.setattr(hub_client, "_send", stand_in)
    shown = cli(capsys, "hub", "whoami")
    assert shown.code == 0, shown.err
    assert shown.out.splitlines()[-1].startswith("login from hub.url of ")
    ((_, url, headers),) = stand_in.requests
    assert url == f"{NORTHWIND}/v1/auth/whoami" and headers["Authorization"] == f"Bearer {NORTHWIND_TOKEN}"

    # A harness without hub.url, and no harness at all, sign in with ~/.evo/hub as before
    monkeypatch.chdir(harness(tmp_path / "plain", None))
    assert load_credentials().token == MACHINE_TOKEN
    monkeypatch.chdir(tmp_path)
    assert load_credentials().token == MACHINE_TOKEN

    # The session's directory of a hook, then CLAUDE_PROJECT_DIR, come before the cwd
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(inside))
    assert load_credentials().token == NORTHWIND_TOKEN
    hub_client.look_from(tmp_path)
    assert load_credentials().token == MACHINE_TOKEN
    hub_client.look_from(None)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR")

    # The pair, then $EVO_HUB_HOME, come before hub.url
    monkeypatch.chdir(inside)
    monkeypatch.setenv("EVO_HUB_HOME", str(home / ".evo" / "hub"))
    assert load_credentials().token == MACHINE_TOKEN
    assert load_credentials().source.startswith("EVO_HUB_HOME")
    pair(monkeypatch)
    assert load_credentials().token == RUN_TOKEN
    monkeypatch.delenv("EVO_HUB_HOME")
    monkeypatch.delenv(TOKEN_VARIABLE)

    # A URL that differs in anything but a trailing slash has no login here: no token goes anywhere
    stand_in.requests.clear()
    for other in (
        "https://agents.northwind.example:8443",
        "https://agents.northwind.example/v2",
        "https://hub.lumen.example.org",
    ):
        monkeypatch.chdir(harness(tmp_path / other.split("//")[1].replace(":", "-").replace("/", "-"), other))
        with pytest.raises(NotSignedIn, match=f"run `evo-agents hub login --url {other}`"):
            load_credentials()
        refused = cli(capsys, "hub", "whoami")
        assert refused.code == 1 and f"evo-agents hub login --url {other}" in refused.err
    assert stand_in.requests == [], "neither the lumen token nor the northwind token was sent to another URL"

    # A hub.url check_url refuses is an error, not a fallback to ~/.evo/hub
    monkeypatch.chdir(harness(tmp_path / "plain-http", "http://agents.northwind.example"))
    with pytest.raises(HubError, match="must use https"):
        load_credentials()


class LoginStandIn:
    """The hub's side of ``client.login``: /v1/auth/config, then /v1/auth/github answering a new token each time."""

    def __init__(self):
        self.requests: list[tuple[str, str, dict]] = []
        self.issued = 0

    def __call__(self, method, url, headers, data, timeout):
        self.requests.append((method, url, dict(headers)))
        if url.endswith("/v1/auth/config"):
            return 200, json.dumps({"github_client_id": "northwind-client"}).encode()
        if url.endswith("/v1/auth/github"):
            self.issued += 1
            body = {"login": "northwind-dev", "admin": False, "token": "evh_" + str(self.issued) * 43}
            return 200, json.dumps(body).encode()
        if url.endswith("/v1/auth/logout"):
            return 200, b"{}"
        return 404, json.dumps({"error": "not_found", "message": "no such route"}).encode()


def test_second_login_keeps_the_first(home, tmp_path, monkeypatch, capsys):
    stand_in = LoginStandIn()
    monkeypatch.setattr(hub_client, "_send", stand_in)
    device = hub_client.DeviceCode("device", "NORT-HWND", "https://github.example/login/device", 900, 5)
    monkeypatch.setattr(hub_client, "start_device_flow", lambda base, client_id: device)
    monkeypatch.setattr(hub_client, "wait_for_token", lambda base, client_id, device, **_: "gho_northwind")
    monkeypatch.chdir(tmp_path)

    signed = cli(capsys, "hub", "login", "--url", NORTHWIND + "/")
    assert signed.code == 0, signed.err
    second = home / ".evo" / "hub-agents.northwind.example"
    assert str(second / "token") in signed.out
    assert credentials_in(home / ".evo" / "hub").token == MACHINE_TOKEN, "the first login is kept"
    assert credentials_in(second).url == NORTHWIND
    assert not any(url.endswith("/logout") for _, url, _ in stand_in.requests), "the lumen token was not revoked"
    assert all(url.startswith(NORTHWIND) for _, url, _ in stand_in.requests)
    assert MACHINE_TOKEN not in json.dumps(stand_in.requests)

    # Signing in again to the same hub replaces its own login and revokes its old token, on that hub alone
    first_token = credentials_in(second).token
    stand_in.requests.clear()
    assert cli(capsys, "hub", "login", "--url", NORTHWIND).code == 0
    assert credentials_in(second).token != first_token
    ((_, url, headers),) = [r for r in stand_in.requests if r[1].endswith("/logout")]
    assert url == f"{NORTHWIND}/v1/auth/logout" and headers["Authorization"] == f"Bearer {first_token}"
    assert sorted(p.name for p in (home / ".evo").iterdir()) == ["hub", "hub-agents.northwind.example"]

    # Inside the harness of that hub, a bare `hub login` signs in to its hub.url, and logout removes that login alone
    monkeypatch.chdir(harness(tmp_path / "northwind", NORTHWIND))
    assert cli(capsys, "hub", "login").code == 0
    assert credentials_in(second).token.startswith("evh_3")
    assert cli(capsys, "hub", "logout").code == 0
    assert not (second / "config.json").exists()
    assert credentials_in(home / ".evo" / "hub").token == MACHINE_TOKEN


def test_the_first_login_goes_to_evo_hub_and_a_third_hub_gets_its_own(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    evo = tmp_path / "home" / ".evo"
    assert hub_client.login_dir(NORTHWIND) == evo / "hub"
    sign_in(evo / "hub", NORTHWIND, "northwind-dev", NORTHWIND_TOKEN)
    assert hub_client.login_dir(NORTHWIND) == evo / "hub"
    assert hub_client.login_dir("https://hub.lumen.example") == evo / "hub-hub.lumen.example"
    sign_in(evo / "hub-hub.lumen.example", "https://hub.lumen.example/v1", "lumen-dev", OTHER_TOKEN)
    assert hub_client.login_dir("https://hub.lumen.example") == evo / "hub-hub.lumen.example-2"
    assert hub_client.login_dir("https://hub.lumen.example/v1") == evo / "hub-hub.lumen.example"
