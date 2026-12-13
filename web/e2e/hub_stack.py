"""The hub the Playwright tests run against: a database of its own on the test Postgres, a fake GitHub, and
``evo-agents hub serve`` from this checkout, plus a small control server the tests use to sign in.

playwright.config.ts starts it as a web server and waits for GET /health on the control port, which answers only
once the API is up. SIGTERM or SIGINT stops the API and the fake and drops the database and its role.

Signing in goes through the real web flow: the browser follows /v1/auth/web/login to the fake github.com, which
signs in whoever the ``fake_github_login`` cookie names (``login:id``) on the fake's host, the way a browser
already signed in to github.com would be. Each Playwright context sets its own cookie, so tests can run in
parallel. Seeding goes through the real API too: POST /github/token hands out a GitHub token the fake issued to the
hub's app, which POST /v1/auth/github trades for a machine token.

The blob store is moto's S3 server in this process (``tests.hub.s3``, the one the Python tests use), never a real
one: ``pg.clean_env`` drops every EVO_HUB_S3_* variable of the shell first, and the stack starts one moto server on a
free port with a bucket and key pair of its own, which every spec shares. Skills are published through the real
upload, commit and publish routes, and a browser sent to a presigned GET downloads the bundle from it. POST
/skills/bundle {name, description, files} packs a skill directory with ``evo_agents.hub.skills.pack`` and answers
the bundle as base64 with its SHA-256, since the tests have no tar.gz writer of their own. The knowledge graph tests
push their fixture through the same store, and POST /kg/seed and /kg/build run the worker's build in this process
(``kg_seed.py``), as POST /kg/extract runs its read of uploaded archives. POST /merge-queue/seed writes a project's merge queue on GitLab as the hub's job would leave it
(``merge_seed.py``), since no GitLab answers the stack. POST /loop/seed writes the work items a project's Loop would
leave after a few weeks of a goal (``loop_seed.py``), since the stack runs no worker to tick it. POST /plugin-notice/seed writes the Inbox notice an isolated plugin sends
(``plugin_notice_seed.py``). POST /probes/seed writes a probe's weekly probe runs (``probe_seed.py``), since the stack
runs no probe session. POST /workers/heartbeat {worker_id, runtimes, checkouts, seconds_ago, agent_commit, self_update,
self_update_hours, features, browser} records what a worker daemon's heartbeat would (its time, the runtimes and checkouts it
reports, the commit its install was built from and what it says of updating itself, which the hub has kept for
``self_update_hours``, and the features it says), without the worker's token the heartbeat route needs. POST
/machines/history {worker_id, hours, disk_from, disk_to, gaps} fills in the minute samples of that worker's machine
over the last ``hours``, for the charts and the heartbeat of the machine page. POST
/workers/pool {worker_id, agent} makes a member's worker a node of the pool of agent ``agent``, where alone a run of
that agent goes (``join_agent_pool``), and POST /pools/owner {agent, login} gives that pool to a member, as the pool of
a project's default agent is the member's who registered it (``own_agent_pool``).

The terminal specs need the worker's end of a run's terminal: POST /terminal/worker {run_id, token} connects it the way
the daemon does (``FakeTerminal``: the worker's token and protocol header, retried until a browser waits on the run)
over a real PTY, whose line discipline echoes what is typed and whose program answers each line with ``echo: <line>``
and each resize with ``size: <cols>x<rows>``; GET /terminal/worker/<run_id> says how it went. POST /sessions/age
{login, hours} makes that member's web sessions that many hours older, for the 12-hour limit of the terminal.

The browser view spec needs the worker's end of a run's live browser: POST /browser/worker {run_id, token} connects it
the way the daemon's broker does (``fake_browser.FakeBrowser``: the worker's token and protocol header), with two tabs
whose screens are stills of one colour and a mode that follows the run's state; GET /browser/worker/<run_id> says what
it got (the views, the ACKs and every event the page sent), and POST /browser/worker/end {run_id, how} drops its end
(``drop``), connects it again (``resume``) or closes the run's browser (``close``).

The Insights specs need runs that ended on earlier days: POST /runs/backdate {run_id, days, seconds} moves an ended run
``days`` whole UTC days back, every time of it alike, and with ``seconds`` makes it start that long before it ended.

The Curator specs need the night's review run without waiting for the hub's worker: POST /curator/collect runs one pass
of the job curator.collect (``evo_agents.hub.server.collect.collect``) on the stack's database, as that worker does
every minute: in each charter's window it counts the night's figures and queues the night's review run. POST
/curator/brief {project, at} sends that project's morning brief as the job curator.brief would at ``at``. POST
/curator/fire {project} runs one pass of the night shift (``hub.fire_schedules``) for that project's schedule alone,
on a hub without the Curator's App as this one is, so a planned change the night shift passes over keeps why.

The canvas specs need the value check without the hub's worker: POST /canvas/value-check {project} runs one pass of the
core plugin canvas's job value_check for that project alone (``evo_agents.hub.server.canvas.value_check``), as the
worker does on each batch of its signals: each test card against the signals of its metric, as evidence the hub writes
and proposals of a change of status.

The SRS specs need the settle chat a review of @ba opens without waiting for the hub's worker: POST /plugins/deliver
{project} runs one pass of the job hub.deliver_plugin_events (``evo_agents.hub.plugin.events``) over that project's
pending deliveries alone, so other specs' deliveries stay as they expect. The stack has no plugin host, so only a core
plugin's contribution, which runs in the hub, is delivered: the srs contribution reviews, which opens the chat. The
handle of @ba is the hub's, so one project of a stack enables it; the pages that only need a review with findings get
them from POST /srs/findings {project, slug, findings}, which writes them as @ba's tool does (``srs_findings``, on the
document's latest version, with its label), each {kind, level, summary, sources, item (a code), status, resolution,
resolution_sources, settled_by (a login), chat_link}, and answers their ids.

The Releases specs need cycles without a GitHub App to read tags or CI: POST /releases/seed {project, worker_id,
stopped} plays the release job for that project's schedule (``release_seed.py``): two cycles that ended, and one open
whose tag is red and whose fix run is queued, or with ``stopped`` one stopped on its red test with a decision for its
owner and a thread in the project's triage chat.

The admin specs need tokens nobody used lately: POST /tokens/idle {token_id, days} makes a token look last used
``days`` days ago, its expiry TOKEN_TTL after that, as the hub would have left it; the token must not be used again,
since a use moves both forward.

The Telegram specs need the hub's bot without Telegram: the stack serves a fake Bot API (``fake_telegram.py``) on a
free port, points EVO_HUB_TELEGRAM_API_URL at it, and sets the fake's token and webhook secret, so the channel is on.
The bot is the core plugin telegram of evo-agents-core-plugins: the stack's Python has deploy/hub/core-plugins.txt
installed after evo-ak, as CI's web-e2e job has. POST /telegram/start {code, chat_id, username} plays the member
pressing Start in Telegram: it posts the update ``/start <code>`` from that private chat to the hub's webhook, with the
secret header, and answers what the hub did with it. GET /telegram/sent lists the messages the bot sent.

The hub seals secrets with an EVO_HUB_SECRETS_KEY of its own, made for each start, and has no GitHub App: a run gets
the owner's secrets as leases, and a repo on github.com that no git secret covers is missing with that reason.

The plugin specs need a plugin to publish and the tests' core plugin. The hub trusts the publisher acme with the
Ed25519 key of the Python tests (``tests.plugins.samples``), and POST /plugins/bundle {id, version} packs the sample
plugin of tests/fixtures/plugins/sample under that id and version and signs it with that key, answering the bundle as
base64 with its SHA-256 and the signature, which a spec publishes and installs through the real API. The hub runs
through e2e/hub_serve.py, which puts the core plugin notes (tests/hub/core_notes.py) in its image: its table in the
chain of migrations and its native page, which the web's end-to-end build carries. The market spec seeds a market
repo and a plugin's releases on the fake GitHub with POST /market/seed and /market/release (``market_seed.py``).

``pnpm screenshots`` seeds its demo through the API and three routes of ``demo/stack.py``: POST /demo/kg writes the
demo's repos and harness and pushes and builds their graph, POST /demo/retime sets the times the hub stamped to the
demo's fixed clock, and POST /demo/keepalive keeps its workers online and its runs leased.

Web Push is on, with a VAPID key made for each start, so GET /v1/push/config says so and the notification settings
page offers push. The specs fake the browser's push manager: the devices the hub holds point at no real subscription,
and a spec answers a test push in the browser before it reaches the hub, so nothing is pushed to a real service.

Environment: EVO_HUB_TEST_DSN (required, a superuser DSN), E2E_API_PORT (18324), E2E_STACK_PORT (18325),
E2E_WEB_ORIGIN (http://localhost:3324, the hub's public URL), E2E_ADMIN_LOGIN (e2e-admin).
"""

from __future__ import annotations

import base64
import fcntl
import importlib
import json
import os
import secrets
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import urllib.request
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

ROOT = Path(__file__).resolve().parents[2]  # the evo-agents checkout this web/ belongs to
sys.path.insert(0, str(ROOT))

from demo.stack import Demo  # noqa: E402
from fake_browser import FakeBrowser  # noqa: E402
from fake_telegram import SECRET as TELEGRAM_SECRET  # noqa: E402
from fake_telegram import SECRET_HEADER as TELEGRAM_SECRET_HEADER  # noqa: E402
from fake_telegram import TOKEN as TELEGRAM_TOKEN  # noqa: E402
from fake_telegram import FakeTelegram, private_chat, text_update  # noqa: E402
from kg_seed import KgSeeder  # noqa: E402
from loop_seed import seed as seed_loop  # noqa: E402
from market_seed import MarketRepos  # noqa: E402
from merge_seed import seed as seed_merge_queue  # noqa: E402
from plugin_notice_seed import seed as seed_plugin_notice  # noqa: E402
from probe_seed import seed as seed_probes  # noqa: E402
from release_seed import seed_release  # noqa: E402

from tests.hub import pg  # noqa: E402
from tests.hub.fake_github import Account, FakeGitHub, Recorded  # noqa: E402
from tests.hub.s3 import fake_s3  # noqa: E402
from tests.plugins.samples import ed25519_publishers  # noqa: E402

LOGIN_COOKIE = "fake_github_login"
STATE_DIR = Path(__file__).resolve().parent / ".stack"
READY_TIMEOUT = 90.0


_AUTHORIZE_LOCK = threading.Lock()  # _authorize reads the shared browser_account field


class BrowserGitHub(FakeGitHub):
    """The fake GitHub, with the browser's signed-in account read from a cookie instead of one shared field, and the
    market repos and plugin releases of ``market_seed``."""

    def __post_init__(self):
        super().__post_init__()
        self.market = MarketRepos()

    def answer(self, method: str, path: str, query: dict, headers: dict, body: str):
        market = self.market.answer(method, path, query, headers, self.url)
        if market is not None:
            self.requests.append(Recorded(method, path, query, headers, body))
            return market
        if method == "GET" and path == "/login/oauth/authorize":
            self.requests.append(Recorded(method, path, query, headers, body))
            return self._authorize_as(query, _cookie_account(headers.get("cookie", "")))
        return super().answer(method, path, query, headers, body)

    def _authorize_as(self, query: dict, account: Account | None):
        if account is None:
            return 403, {"error": f"nobody is signed in to the fake github.com: set the {LOGIN_COOKIE} cookie"}
        with _AUTHORIZE_LOCK:
            saved, self.browser_account = self.browser_account, account
            try:
                return self._authorize(query)
            finally:
                self.browser_account = saved


def _cookie_account(header: str) -> Account | None:
    for part in header.split(";"):
        name, _, value = part.strip().partition("=")
        if name == LOGIN_COOKIE and value:
            login, _, github_id = unquote(value).partition(":")
            if login and github_id.isdigit():
                return Account(login, int(github_id))
    return None


def vapid_key() -> str:
    """A VAPID private key for one start of the stack: a P-256 scalar in base64url, as EVO_HUB_VAPID_PRIVATE_KEY takes."""
    from cryptography.hazmat.primitives.asymmetric import ec

    scalar = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
    return base64.urlsafe_b64encode(scalar.to_bytes(32, "big")).rstrip(b"=").decode()


# The hub's modules the control routes import on first use. Two requests that arrive together on a fresh stack would
# import them in two threads at once, which Python's import system does not survive (a KeyError of a module half
# imported, a _DeadlockError on a module lock): the stack imports them once before it serves.
WARM_MODULES = (
    "evo_agents.hub.server.app",
    "evo_agents.hub.server.collect",
    "evo_agents.hub.server.curator.routes.charter",
    "evo_agents.hub.server.curator.service.shift",
    "evo_agents.hub.server.brief",
    "evo_agents.hub.server.releases.service.cycles",
    "evo_agents.hub.server.canvas.value_check",
    "evo_agents.hub.server.probes.service.runs",
    "evo_agents.hub.plugin.events",
    "evo_agents.hub.kg.build.build",
    "evo_agents.hub.worker",
)


def warm_imports() -> None:
    for name in WARM_MODULES:
        importlib.import_module(name)


def create_database(admin_dsn: str):
    """A database and owner role of its own, named for this stack (pytest's own databases are left alone)."""
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    name = f"evo_hub_e2e_{secrets.token_hex(6)}"
    password = f"Pw{secrets.token_hex(16)}"
    with pg.admin(admin_dsn) as conn:
        conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(name), sql.Literal(password)))
        conn.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(name), sql.Identifier(name)))
    params = conninfo_to_dict(admin_dsn)
    host = quote(params.get("host") or "localhost", safe="")
    port = params.get("port") or "5432"
    dsn = f"postgresql://{name}:{password}@{host}:{port}/{name}"
    return pg.Database(name, password, dsn, make_conninfo(admin_dsn, dbname=name))


def drop_database(admin_dsn: str, db) -> None:
    from psycopg import sql

    with pg.admin(admin_dsn) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(db.name)))
        conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(db.name)))


def wait_for(url: str, proc: subprocess.Popen, log_path: Path) -> None:
    deadline = time.monotonic() + READY_TIMEOUT
    while True:
        if proc.poll() is not None:
            raise RuntimeError(f"hub serve exited with {proc.returncode}:\n{log_path.read_text(encoding='utf-8')}")
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except OSError:
            pass
        if time.monotonic() > deadline:
            raise RuntimeError(f"hub serve did not answer {url} within {READY_TIMEOUT:.0f}s")
        time.sleep(0.2)


def skill_bundle(body: dict) -> dict:
    """A skill directory named ``name`` with a SKILL.md (``description``, ``text``) and ``files`` (path to text),
    packed as `hub skills publish` packs it."""
    from evo_agents.hub.skills import pack

    name = str(body["name"])
    description = str(body.get("description") or f"Use when testing {name}")
    with tempfile.TemporaryDirectory(prefix="e2e-skill-") as root:
        directory = Path(root) / name
        directory.mkdir()
        text = f"---\nname: {name}\ndescription: {description}\n---\n{body.get('text') or name}\n"
        (directory / "SKILL.md").write_text(text, encoding="utf-8")
        for path, content in dict(body.get("files") or {}).items():
            (directory / path).parent.mkdir(parents=True, exist_ok=True)
            (directory / path).write_text(str(content), encoding="utf-8")
        bundle = pack(directory)
    return {"data": base64.b64encode(bundle.data).decode(), "sha256": bundle.sha256, "size": bundle.size}


def plugin_bundle(body: dict) -> dict:
    """The sample plugin of tests/fixtures/plugins/sample as plugin ``id`` at ``version``, packed as `evo-agents plugin
    pack` packs it and signed with the key of publisher acme, which this hub trusts."""
    import shutil

    from evo_agents.plugins.bundle import pack
    from tests.plugins.samples import ed25519_signature

    with tempfile.TemporaryDirectory(prefix="e2e-plugin-") as root:
        directory = Path(root) / "plugin"
        shutil.copytree(ROOT / "tests" / "fixtures" / "plugins" / "sample", directory)
        manifest_path = directory / "evo-plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest.update({key: str(body[key]) for key in ("id", "version", "name") if body.get(key)})
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        bundle = pack(directory)
    return {
        "data": base64.b64encode(bundle.data).decode(),
        "sha256": bundle.sha256,
        "size": len(bundle.data),
        "signature": ed25519_signature(bundle.data),
    }


def stamp_heartbeat(dsn: str, body: dict) -> dict:
    """What a worker's heartbeat records: its time (``seconds_ago`` before now) and, when given, the runtimes and
    checkouts it reports. ``agent_commit``, ``self_update``, ``features`` and ``browser`` are set when the body names them, as
    the heartbeat route sets them from each heartbeat; ``self_update_hours`` backdates when the hub first got that
    state, so a long wait need not take hours. 404 for a worker the stack does not have."""
    import psycopg
    from psycopg.types.json import Jsonb

    runtimes = Jsonb(body["runtimes"]) if isinstance(body.get("runtimes"), dict) else None
    checkouts = Jsonb(body["checkouts"]) if isinstance(body.get("checkouts"), dict) else None
    sets, params = [], []
    if "agent_commit" in body:
        sets.append("agent_commit = %s")
        params.append(body["agent_commit"])
    if "features" in body:
        sets.append("features = %s")
        params.append(list(body["features"]) if isinstance(body["features"], list) else None)
    if "browser" in body:
        sets.append("browser = %s")
        params.append(Jsonb(body["browser"]) if isinstance(body["browser"], dict) else None)
    if "self_update" in body:
        report = body["self_update"] if isinstance(body["self_update"], dict) else None
        sets.append("self_update = %s, self_update_since = CASE WHEN %s THEN now() - make_interval(secs => %s) END")
        params += [
            Jsonb(report) if report else None,
            report is not None,
            float(body.get("self_update_hours") or 0) * 3600,
        ]
    with psycopg.connect(dsn, autocommit=True) as conn:
        row = conn.execute(
            "UPDATE workers SET last_heartbeat_at = now() - make_interval(secs => %s), "
            "runtimes = coalesce(%s, runtimes), checkouts = coalesce(%s, checkouts)"
            + "".join(f", {part}" for part in sets)
            + " WHERE id = %s RETURNING id, last_heartbeat_at",
            (float(body.get("seconds_ago") or 0), runtimes, checkouts, *params, int(body["worker_id"])),
        ).fetchone()
    if row is None:
        raise LookupError(f"no worker {body['worker_id']}")
    return {"worker_id": row[0], "last_heartbeat_at": row[1].isoformat()}


def seed_machine_history(dsn: str, body: dict) -> dict:
    """``hours`` of minute samples for the machine of worker ``worker_id`` and its owner, as its heartbeats would have
    left them (``evo_agents.hub.machine_samples``): CPU and memory on a slow wave, free disk going from ``disk_from`` to
    ``disk_to`` GB, and no sample in each [minutes_ago, minutes] of ``gaps``. The minute holding now is left to the
    heartbeat. 404 for a worker the stack does not have."""
    import math

    import psycopg

    hours = float(body.get("hours") or 24)
    disk_from, disk_to = float(body.get("disk_from") or 40), float(body.get("disk_to") or 30)
    gaps = [(int(ago), int(minutes)) for ago, minutes in body.get("gaps") or []]
    total = int(hours * 60)
    with psycopg.connect(dsn, autocommit=True) as conn:
        row = conn.execute(
            "SELECT coalesce(machine, hostname), owner_id FROM workers WHERE id = %s", (int(body["worker_id"]),)
        ).fetchone()
        if row is None:
            raise LookupError(f"no worker {body['worker_id']}")
        machine, owner_id = row
        rows = []
        for ago in range(total, 0, -1):
            if any(start >= ago > start - minutes for start, minutes in gaps):
                continue
            share = (total - ago) / total
            wave = math.sin(ago / 90) + 0.4 * math.sin(ago / 17)
            rows.append(
                (
                    machine,
                    owner_id,
                    ago,
                    int(body["worker_id"]),
                    max(min(22 + 14 * wave, 100), 0),
                    2.6 + wave,
                    4 + 3 * wave,
                    max(min(64 + 5 * wave, 100), 0),
                    0.0,
                    disk_from + (disk_to - disk_from) * share,
                )
            )
        with conn.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO machine_samples (machine, owner_id, minute, heartbeats, worker_ids, cpu_pct, load1,"
                " pressure_pct, memory_used_pct, stall_pct, disk_free_gb)"
                " VALUES (%s, %s, date_trunc('minute', now()) - make_interval(mins => %s), 1, ARRAY[%s]::bigint[],"
                " %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                rows,
            )
    return {"machine": machine, "samples": len(rows)}


def join_agent_pool(dsn: str, body: dict) -> dict:
    """Worker ``worker_id`` made a node of the pool of agent ``agent`` (``agent-<handle>``), as the Python tests'
    ``join_pool`` makes one (tests/hub/test_runs.py): the hub has no route that moves a registered worker into a pool,
    and a machine that joins with a join token is a new worker of the pool's owner, while the specs' workers are their
    members' own. A run of an agent goes to a node of its pool alone; the spec then sends the node's doctor report,
    which makes it ready. 404 for a worker or an agent's pool the stack does not have."""
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as conn:
        row = conn.execute(
            "UPDATE workers SET pool_id = pool.id FROM (SELECT id, name FROM worker_pools "
            "WHERE agent_id IS NOT NULL AND lower(name) = lower(%s)) AS pool WHERE workers.id = %s "
            "RETURNING workers.id, pool.name",
            (f"agent-{body['agent']}", int(body["worker_id"])),
        ).fetchone()
    if row is None:
        raise LookupError(f"no worker {body['worker_id']}, or agent @{body['agent']} has no pool")
    return {"worker_id": row[0], "pool": row[1]}


def own_agent_pool(dsn: str, body: dict) -> dict:
    """The pool of agent ``agent`` given to member ``login``, as the pool of a project's default agent is the member's who
    registered the project: the night shift dispatches its runs as that pool's owner (``curator._duty_owner``). The
    specs' projects are registered by the hub admin, who holds no grant on them, so a spec gives the pool to its member,
    as the Python tests' ``home_node`` does (tests/hub/test_curator.py). 404 for an agent's pool or a member the stack
    does not have."""
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as conn:
        row = conn.execute(
            "UPDATE worker_pools SET owner_id = member.id FROM (SELECT id FROM users WHERE login = %s) AS member "
            "WHERE worker_pools.agent_id IS NOT NULL AND lower(worker_pools.name) = lower(%s) "
            "RETURNING worker_pools.id, worker_pools.name",
            (str(body["login"]), f"agent-{body['agent']}"),
        ).fetchone()
    if row is None:
        raise LookupError(f"agent @{body['agent']} has no pool, or the stack has no member {body['login']}")
    return {"pool_id": row[0], "pool": row[1]}


def age_sessions(dsn: str, body: dict) -> dict:
    """Make the web sessions of member ``login`` ``hours`` older than they are."""
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as conn:
        rows = conn.execute(
            "UPDATE tokens SET created_at = created_at - make_interval(hours => %s) "
            "WHERE kind = 'web' AND user_id = (SELECT id FROM users WHERE login = %s) RETURNING id",
            (int(body["hours"]), str(body["login"])),
        ).fetchall()
    return {"sessions": len(rows)}


BACKDATE_RUN = """
UPDATE runs
   SET finished_at = finished_at - make_interval(secs => %(shift)s),
       started_at = CASE WHEN %(seconds)s::float8 IS NULL THEN started_at - make_interval(secs => %(shift)s)
                         ELSE finished_at - make_interval(secs => %(shift)s + %(seconds)s::float8) END,
       leased_at = CASE WHEN %(seconds)s::float8 IS NULL OR leased_at IS NULL
                        THEN leased_at - make_interval(secs => %(shift)s)
                        ELSE least(leased_at - make_interval(secs => %(shift)s),
                                   finished_at - make_interval(secs => %(shift)s + %(seconds)s::float8)) END,
       queued_at = queued_at - make_interval(secs => %(shift)s + coalesce(%(seconds)s::float8, 0))
 WHERE id = %(run)s AND finished_at IS NOT NULL
RETURNING id, started_at, finished_at
"""


def backdate_run(dsn: str, body: dict) -> dict:
    """Move ended run ``run_id`` ``days`` whole UTC days back (its queue, lease, start and end times alike), and with
    ``seconds`` make it start that long before it ended. LookupError for a run that has not ended."""
    import psycopg

    seconds = body.get("seconds")
    params = {
        "run": int(body["run_id"]),
        "shift": float(int(body.get("days") or 0) * 86_400),
        "seconds": None if seconds is None else float(seconds),
    }
    with psycopg.connect(dsn, autocommit=True) as conn:
        row = conn.execute(BACKDATE_RUN, params).fetchone()
    if row is None:
        raise LookupError(f"no ended run {body['run_id']}")
    return {"run_id": row[0], "started_at": row[1].isoformat() if row[1] else None, "finished_at": row[2].isoformat()}


MEMORY_STATE = """
UPDATE memories SET
    archived_at = CASE WHEN %(archived)s THEN now() - interval '1 day' ELSE archived_at END,
    stale_at = CASE WHEN %(stale)s THEN now() - interval '1 day' ELSE stale_at END,
    read_at = CASE WHEN %(read)s THEN now() - interval '2 hours' ELSE read_at END
WHERE id = %(memory)s AND profile_id IS NOT NULL
RETURNING id, archived_at, stale_at, read_at
"""


def memory_state(dsn: str, body: dict) -> dict:
    """Mark agent's memory ``memory_id`` as the daily upkeep would: ``archived`` (out of the agent's index), ``stale``
    (a path it cites is gone), and ``read`` (a run of the agent opened it two hours ago). LookupError for a memory that
    is no agent's."""
    import psycopg

    params = {
        "memory": int(body["memory_id"]),
        "archived": bool(body.get("archived")),
        "stale": bool(body.get("stale")),
        "read": bool(body.get("read")),
    }
    with psycopg.connect(dsn, autocommit=True) as conn:
        row = conn.execute(MEMORY_STATE, params).fetchone()
    if row is None:
        raise LookupError(f"no agent's memory {body['memory_id']}")
    marks = zip(("archived_at", "stale_at", "read_at"), row[1:], strict=True)
    return {"memory_id": row[0], **{k: v.isoformat() if v else None for k, v in marks}}


def idle_token(dsn: str, body: dict) -> dict:
    """Make token ``token_id`` last used ``days`` days ago and expire TOKEN_TTL after that. LookupError for a token
    the stack never issued."""
    import psycopg

    from evo_agents.hub.server.security import TOKEN_TTL

    with psycopg.connect(dsn, autocommit=True) as conn:
        row = conn.execute(
            "UPDATE tokens SET last_used_at = now() - make_interval(days => %(days)s), "
            "created_at = least(created_at, now() - make_interval(days => %(days)s)), "
            "expires_at = now() - make_interval(days => %(days)s) + %(ttl)s "
            "WHERE id = %(id)s RETURNING id, last_used_at, expires_at",
            {"days": int(body["days"]), "ttl": TOKEN_TTL, "id": int(body["token_id"])},
        ).fetchone()
    if row is None:
        raise LookupError(f"no token {body['token_id']}")
    return {"token_id": row[0], "last_used_at": row[1].isoformat(), "expires_at": row[2].isoformat()}


def collect_curator(dsn: str) -> dict:
    """One pass of the job curator.collect over every night_shift schedule of the stack's hub, at the database's now;
    what it answers (how many schedules queued their review run, and so on)."""
    import asyncio

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from evo_agents.hub.server.collect import collect

    async def once() -> dict:
        engine = create_async_engine(dsn.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool)
        try:
            return await collect(engine)
        finally:
            await engine.dispose()

    return asyncio.run(once())


def value_check(dsn: str, body: dict) -> dict:
    """One pass of the value check over the canvases of one project, as the hub's worker runs it on a batch of the
    project's signals; what it did, counted. Other specs' projects are left alone."""
    import asyncio

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from evo_agents.hub.server.canvas.value_check import check_project

    async def once() -> dict:
        engine = create_async_engine(dsn.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool)
        try:
            return await check_project(engine, None, str(body["project"]))
        finally:
            await engine.dispose()

    return asyncio.run(once())


def brief_curator(dsn: str, body: dict) -> dict:
    """The morning brief of one project, as the job curator.brief sends it at ``at`` (an ISO time with its zone): the
    words it answers for that project's schedule. Other specs' projects are left alone, so their Inboxes stay as they
    expect."""
    import asyncio
    from datetime import datetime

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from evo_agents.hub.server.brief import _send
    from evo_agents.hub.server.curator.repository.shift import due_schedules

    at = datetime.fromisoformat(str(body["at"]))

    async def once() -> dict:
        engine = create_async_engine(dsn.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool)
        try:
            async with engine.begin() as conn:
                rows = [row for row in (await conn.execute(due_schedules(at))).all() if row.project == body["project"]]
            outcomes = []
            for row in rows:
                async with engine.begin() as conn:
                    outcomes.append(await _send(conn, row))
            return {"outcomes": outcomes}
        finally:
            await engine.dispose()

    return asyncio.run(once())


def fire_curator(dsn: str, body: dict) -> dict:
    """One pass of the night shift for one project's schedule, as ``hub.fire_schedules`` runs it every minute at the
    database's now (``evo_agents.hub.server.curator.service.shift._fire``): the night's review run, a judge run or a
    Builder, each when it may. The stack has no Curator App, so a planned change on GitHub waits for its ruleset and
    keeps that as its reason. Other specs' projects are left alone, so their runs and changes stay as they expect."""
    import asyncio

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from evo_agents.hub.server.curator.repository.shift import due_schedules
    from evo_agents.hub.server.curator.service.shift import _fire

    async def once() -> dict:
        engine = create_async_engine(dsn.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool)
        try:
            async with engine.begin() as conn:
                rows = [
                    row for row in (await conn.execute(due_schedules(None))).all() if row.project == body["project"]
                ]
            outcomes = []
            for row in rows:
                async with engine.begin() as conn:
                    outcomes.append(await _fire(conn, row, curator_app=False))
            return {"outcomes": outcomes}
        finally:
            await engine.dispose()

    return asyncio.run(once())


def deliver_plugin_events(dsn: str, body: dict) -> dict:
    """One pass of the job hub.deliver_plugin_events over the pending deliveries of project ``project`` alone, each in
    a transaction of its own as the job tries it: how many were delivered, are to be tried again, and failed."""
    import asyncio

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from evo_agents.hub.plugin.events import _deliver_one
    from evo_agents.hub.tables import core as tables

    d, p = tables.plugin_deliveries, tables.projects
    pending = (
        select(d.c.id)
        .join(p, p.c.id == d.c.project_id)
        .where(p.c.name == str(body["project"]), d.c.state == "pending")
        .order_by(d.c.id)
    )

    async def once() -> dict:
        engine = create_async_engine(dsn.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool)
        report = {"delivered": 0, "retried": 0, "failed": 0}
        try:
            async with engine.begin() as conn:
                due = (await conn.execute(pending)).scalars().all()
            for delivery_id in due:
                outcome = await _deliver_one(engine, delivery_id, None, None, lambda name, tier: False, set())
                if outcome is not None:
                    report[outcome] += 1
            return report
        finally:
            await engine.dispose()

    return asyncio.run(once())


def seed_findings(dsn: str, body: dict) -> dict:
    """Write the findings of ``body`` on document ``slug`` of project ``project`` as srs__finding writes them, settled
    ones settled now: {ids}, in order. LookupError for a document, an item code or a login the hub does not hold."""
    from sqlalchemy import create_engine, func, insert, select
    from sqlalchemy.exc import NoResultFound
    from sqlalchemy.pool import NullPool

    from evo_agents.hub.tables import core as tables

    s, p, u = tables.srs, tables.projects, tables.users
    d, v, i, f = s.documents, s.versions, s.items, s.findings
    engine = create_engine(dsn.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool)
    ids = []
    try:
        with engine.begin() as conn:
            where = (p.c.name == str(body["project"])) & (d.c.slug == str(body["slug"]))
            doc = conn.execute(select(d.c.id, d.c.label).join(p, p.c.id == d.c.project_id).where(where)).one()
            version = conn.execute(select(func.max(v.c.id)).where(v.c.document_id == doc.id)).scalar_one()
            for found in body["findings"]:
                status = found.get("status") or "open"
                item = settler = None
                if found.get("item"):
                    item = conn.execute(
                        select(i.c.id).where(i.c.document_id == doc.id, i.c.code == found["item"])
                    ).scalar_one()
                if found.get("settled_by"):
                    settler = conn.execute(select(u.c.id).where(u.c.login == found["settled_by"])).scalar_one()
                values = {
                    "document_id": doc.id,
                    "version_id": version,
                    "item_id": item,
                    "kind": found["kind"],
                    "level": found["level"],
                    "summary": found["summary"],
                    "sources": found["sources"],
                    "status": status,
                    "resolution": found.get("resolution"),
                    "resolution_sources": found.get("resolution_sources") or [],
                    "settled_by": settler,
                    "settled_at": None if status == "open" else func.now(),
                    "chat_link": found.get("chat_link"),
                    "label": doc.label,
                }
                ids.append(conn.execute(insert(f).values(values).returning(f.c.id)).scalar_one())
    except NoResultFound as exc:
        raise LookupError(f"no such document, item or member in {body}") from exc
    finally:
        engine.dispose()
    return {"ids": ids}


INPUT, OUTPUT, RESIZE = 0, 1, 2  # evo_agents.hub.terminal: the frame types
CONNECT_FOR = 30.0  # seconds the fake worker keeps trying while no browser waits


class FakeTerminal:
    """The worker's end of a run's terminal as the daemon holds it, over a real PTY. The PTY's line discipline echoes
    what the browser types; the program on its other side (a thread here) answers each line with ``echo: <line>`` and
    each resize with ``size: <cols>x<rows>``. ``state`` is what GET /terminal/worker/<run_id> answers."""

    def __init__(self, api_url: str, run_id: int, token: str):
        self.url = api_url.replace("http://", "ws://", 1) + f"/v1/worker/runs/{run_id}/terminal"
        self.run_id = run_id
        self.headers = {"Authorization": f"Bearer {token}", "X-Evo-Worker-Protocol": "1"}
        self.state = {"connected": False, "refused": [], "closed": None, "sizes": [], "lines": []}
        self.lock = threading.Lock()  # writes to the PTY's program side

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def _connect(self):
        from websockets.exceptions import ConnectionClosed
        from websockets.sync.client import connect

        deadline = time.monotonic() + CONNECT_FOR
        while True:
            try:
                ws = connect(self.url, additional_headers=self.headers, open_timeout=5, max_size=2**20)
                try:
                    return ws, ws.recv(timeout=10)  # the browser's size comes first
                except ConnectionClosed as exc:  # refused: no browser waits yet, or the run is not interactive
                    self.state["refused"].append(exc.rcvd.code if exc.rcvd else None)
            except (OSError, TimeoutError) as exc:
                self.state["refused"].append(type(exc).__name__)
            if time.monotonic() > deadline:
                return None, None
            time.sleep(0.3)

    def _say(self, slave: int, text: str) -> None:
        with self.lock:
            os.write(slave, text.encode())

    def _resize(self, master: int, slave: int, payload: bytes, announce: bool) -> None:
        cols, rows = struct.unpack(">HH", payload)
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        self.state["sizes"].append([cols, rows])
        if announce:
            self._say(slave, f"\nsize: {cols}x{rows}\n$ ")

    def _program(self, slave: int) -> None:
        while True:
            try:
                data = os.read(slave, 4096)  # a whole line: the PTY is in canonical mode
            except OSError:
                return
            if not data:
                return
            for line in data.decode(errors="replace").splitlines():
                self.state["lines"].append(line)
                self._say(slave, f"echo: {line}\n$ ")

    def _pump(self, ws, master: int) -> None:
        while True:
            try:
                data = os.read(master, 16 * 1024)
            except OSError:
                return
            if not data:
                return
            try:
                ws.send(bytes((OUTPUT,)) + data)
            except Exception:  # the hub closed the session
                return

    def _run(self) -> None:
        from websockets.exceptions import ConnectionClosed

        ws, first = self._connect()
        if ws is None:
            self.state["closed"] = "never connected"
            return
        self.state["connected"] = True
        master, slave = os.openpty()
        try:
            if isinstance(first, bytes) and first[:1] == bytes((RESIZE,)):
                self._resize(master, slave, first[1:], announce=False)
            cols, rows = self.state["sizes"][-1] if self.state["sizes"] else (80, 24)
            threading.Thread(target=self._program, args=(slave,), daemon=True).start()
            threading.Thread(target=self._pump, args=(ws, master), daemon=True).start()
            self._say(slave, f"fake worker terminal of run {self.run_id}, {cols}x{rows}\n$ ")
            try:
                for message in ws:
                    if not isinstance(message, bytes) or not message:
                        continue
                    if message[0] == INPUT:
                        os.write(master, message[1:])
                    elif message[0] == RESIZE:
                        self._resize(master, slave, message[1:], announce=True)
                self.state["closed"] = ws.close_code
            except ConnectionClosed as exc:
                self.state["closed"] = exc.rcvd.code if exc.rcvd else None
        finally:
            ws.close()
            for fd in (master, slave):
                try:
                    os.close(fd)
                except OSError:
                    pass


def telegram_start(api_url: str, body: dict, update_id: int) -> dict:
    """The member pressing Start in Telegram on a link: ``/start <code>`` from their private chat, to the webhook."""
    chat, sender = private_chat(int(body["chat_id"]), body.get("username"))
    update = text_update(update_id, chat, sender, f"/start {body['code']}")
    request = urllib.request.Request(
        f"{api_url}/v1/telegram/webhook",
        data=json.dumps(update).encode(),
        headers={"Content-Type": "application/json", TELEGRAM_SECRET_HEADER: TELEGRAM_SECRET},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())


def control_server(
    port: int,
    github: BrowserGitHub,
    info: dict,
    seeder: KgSeeder,
    dsn: str,
    api_url: str,
    telegram: FakeTelegram,
) -> ThreadingHTTPServer:
    terminals: dict[int, FakeTerminal] = {}
    browsers: dict[int, FakeBrowser] = {}
    updates = iter(range(1, 1_000_000))
    demo = Demo(seeder, dsn, STATE_DIR / "demo")

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, status: int, payload: dict) -> None:
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # the names http.server calls
            if self.path == "/health":
                self._reply(200, info)
            elif self.path == "/telegram/sent":
                self._reply(200, {"sent": telegram.sent()})
            elif self.path.startswith("/terminal/worker/") and self.path.rsplit("/", 1)[1].isdigit():
                terminal = terminals.get(int(self.path.rsplit("/", 1)[1]))
                self._reply(200, terminal.state) if terminal else self._reply(404, {"error": "no fake terminal"})
            elif self.path.startswith("/browser/worker/") and self.path.rsplit("/", 1)[1].isdigit():
                browser = browsers.get(int(self.path.rsplit("/", 1)[1]))
                self._reply(200, browser.state) if browser else self._reply(404, {"error": "no fake browser"})
            else:
                self._reply(404, {"error": "not found"})

        def do_POST(self):
            length = int(self.headers.get("content-length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            if self.path == "/github/token":
                token = github.issue_token(Account(str(body["login"]), int(body["id"])))
                self._reply(200, {"token": token})
            elif self.path == "/claude/v1/oauth/token":
                # Claude's token endpoint, for the sign-in of the Accounts page: a code that starts with e2e-ok buys a
                # token of a year (its tail makes the token, so a spec knows what to look for); any other is refused.
                code = str(body.get("code", ""))
                if (
                    body.get("grant_type") == "authorization_code"
                    and code.startswith("e2e-ok")
                    and body.get("code_verifier")
                ):
                    answer = {"access_token": f"sk-ant-oat01-{code}", "expires_in": int(body.get("expires_in") or 3600)}
                    self._reply(200, answer | {"account": {"email_address": "member@example.test"}})
                else:
                    self._reply(400, {"error": "invalid_grant"})
            elif self.path == "/skills/bundle":
                self._reply(200, skill_bundle(body))
            elif self.path == "/plugins/bundle":
                try:
                    self._reply(200, plugin_bundle(body))
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path in ("/market/seed", "/market/release"):
                try:
                    seed = github.market.seed if self.path == "/market/seed" else github.market.release
                    self._reply(200, seed(body))
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path == "/workers/heartbeat":
                try:
                    self._reply(200, stamp_heartbeat(dsn, body))
                except LookupError as exc:
                    self._reply(404, {"error": str(exc)})
            elif self.path == "/machines/history":
                try:
                    self._reply(200, seed_machine_history(dsn, body))
                except LookupError as exc:
                    self._reply(404, {"error": str(exc)})
            elif self.path == "/workers/pool":
                try:
                    self._reply(200, join_agent_pool(dsn, body))
                except LookupError as exc:
                    self._reply(404, {"error": str(exc)})
            elif self.path == "/pools/owner":
                try:
                    self._reply(200, own_agent_pool(dsn, body))
                except LookupError as exc:
                    self._reply(404, {"error": str(exc)})
            elif self.path == "/terminal/worker":
                terminal = FakeTerminal(api_url, int(body["run_id"]), str(body["token"]))
                terminals[terminal.run_id] = terminal
                terminal.start()
                self._reply(200, {"started": True})
            elif self.path == "/browser/worker":
                browser = FakeBrowser(api_url, int(body["run_id"]), str(body["token"]), dsn)
                browsers[browser.run_id] = browser
                browser.start()
                self._reply(200, {"started": True})
            elif self.path == "/browser/worker/end":
                browser = browsers.get(int(body["run_id"]))
                how = {"drop": browser.drop, "resume": browser.resume, "close": browser.close} if browser else {}
                if str(body.get("how")) in how:
                    how[str(body["how"])]()
                    self._reply(200, {"done": True})
                else:
                    self._reply(404, {"error": "no fake browser, or how is not drop, resume or close"})
            elif self.path == "/sessions/age":
                self._reply(200, age_sessions(dsn, body))
            elif self.path == "/runs/backdate":
                try:
                    self._reply(200, backdate_run(dsn, body))
                except LookupError as exc:
                    self._reply(404, {"error": str(exc)})
            elif self.path == "/memories/state":
                try:
                    self._reply(200, memory_state(dsn, body))
                except LookupError as exc:
                    self._reply(404, {"error": str(exc)})
            elif self.path == "/tokens/idle":
                try:
                    self._reply(200, idle_token(dsn, body))
                except LookupError as exc:
                    self._reply(404, {"error": str(exc)})
            elif self.path == "/telegram/start":
                try:
                    self._reply(200, telegram_start(api_url, body, next(updates)))
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path == "/curator/brief":
                try:
                    self._reply(200, brief_curator(dsn, body))
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path == "/curator/fire":
                try:
                    self._reply(200, fire_curator(dsn, body))
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path == "/curator/collect":
                try:
                    self._reply(200, collect_curator(dsn))
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path == "/merge-queue/seed":
                try:
                    self._reply(200, seed_merge_queue(dsn, body))
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path == "/plugin-notice/seed":
                try:
                    self._reply(200, seed_plugin_notice(dsn, body))
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path == "/probes/seed":
                try:
                    self._reply(200, seed_probes(dsn, body))
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path == "/loop/seed":
                try:
                    self._reply(200, seed_loop(dsn, body))
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path == "/canvas/value-check":
                try:
                    self._reply(200, value_check(dsn, body))
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path == "/plugins/deliver":
                try:
                    self._reply(200, deliver_plugin_events(dsn, body))
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path == "/srs/findings":
                try:
                    self._reply(200, seed_findings(dsn, body))
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path == "/releases/seed":
                try:
                    self._reply(200, seed_release(dsn, body))
                except LookupError as exc:
                    self._reply(404, {"error": str(exc)})
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path in ("/kg/seed", "/kg/build", "/kg/extract"):
                try:
                    self._reply(200, seeder.handle(self.path, body))
                except Exception as exc:  # the test shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            elif self.path in ("/demo/kg", "/demo/retime", "/demo/keepalive"):
                try:
                    self._reply(200, demo.handle(self.path, body))
                except Exception as exc:  # the spec shows what failed
                    self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
            else:
                self._reply(404, {"error": "not found"})

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


def main() -> int:
    admin_dsn = os.environ.get("EVO_HUB_TEST_DSN", "").strip()
    if not admin_dsn:
        print("hub_stack: EVO_HUB_TEST_DSN is not set (a superuser DSN of a test Postgres)", file=sys.stderr)
        return 2
    api_port = int(os.environ.get("E2E_API_PORT", "18324"))
    stack_port = int(os.environ.get("E2E_STACK_PORT", "18325"))
    web_origin = os.environ.get("E2E_WEB_ORIGIN", "http://localhost:3324").rstrip("/")
    admin_login = os.environ.get("E2E_ADMIN_LOGIN", "e2e-admin")

    stopping = threading.Event()

    def stop(signum, frame):
        stopping.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    STATE_DIR.mkdir(exist_ok=True)
    log_path = STATE_DIR / "hub-serve.log"
    db = create_database(admin_dsn)
    github = BrowserGitHub()
    resources = ExitStack()  # the fake S3, closed after the API stops
    proc = None
    control = None
    telegram = FakeTelegram()
    telegram_server = None
    try:
        github.__enter__()
        s3 = resources.enter_context(fake_s3())
        telegram_server = telegram.serve()  # the hub's bot talks to this fake, never to Telegram
        env = pg.clean_env(
            PYTHONPATH=os.pathsep.join(filter(None, [str(ROOT), os.environ.get("PYTHONPATH")])),
            EVO_HUB_DSN=db.dsn,
            EVO_HUB_DATA_DIR=str(STATE_DIR / "cache"),
            EVO_HUB_ADMINS=admin_login,
            EVO_HUB_GITHUB_CLIENT_ID=github.client_id,
            EVO_HUB_GITHUB_CLIENT_SECRET=github.client_secret,
            EVO_HUB_GITHUB_URL=github.url,
            EVO_HUB_GITHUB_API_URL=github.url,
            EVO_HUB_SESSION_SECRET="e2e-session-" + secrets.token_hex(24),
            EVO_HUB_SECRETS_KEY=secrets.token_urlsafe(32),  # seals the members' secrets (docs/credentials.md)
            EVO_HUB_PUBLIC_URL=web_origin,
            # The Claude sign-in of the Accounts page trades its code at the stack's fake token endpoint.
            EVO_CLAUDE_OAUTH_TOKEN_URL=f"http://127.0.0.1:{stack_port}/claude/v1/oauth/token",
            EVO_HUB_TELEGRAM_BOT_TOKEN=TELEGRAM_TOKEN,
            EVO_HUB_TELEGRAM_WEBHOOK_SECRET=TELEGRAM_SECRET,
            EVO_HUB_TELEGRAM_API_URL=f"http://127.0.0.1:{telegram_server.server_address[1]}",
            EVO_HUB_PLUGIN_PUBLISHERS=ed25519_publishers(),  # acme, with the key of the Python tests
            # Web Push on, with a VAPID key of its own: the settings page subscribes a browser whose push manager the
            # specs fake, so the hub only ever holds devices on fake endpoints, and no spec pushes to a real service.
            EVO_HUB_VAPID_PRIVATE_KEY=vapid_key(),
            EVO_HUB_VAPID_SUBJECT="mailto:e2e@example.test",
            **s3.env(),
        )
        launcher = str(Path(__file__).resolve().parent / "hub_serve.py")  # the hub, with the core plugin notes
        command = [sys.executable, launcher, "--host", "127.0.0.1", "--port", str(api_port)]
        with open(log_path, "w", encoding="utf-8") as log_file:
            proc = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log_file, stderr=subprocess.STDOUT)
        api_url = f"http://127.0.0.1:{api_port}"
        wait_for(f"{api_url}/v1/health/live", proc, log_path)
        info = {"api": api_url, "github": github.url, "s3": s3.endpoint, "admin": admin_login, "database": db.name}
        seeder = KgSeeder(api_url, github, db.dsn, s3.config(), STATE_DIR / "kg")
        warm_imports()
        control = control_server(stack_port, github, info, seeder, db.dsn, api_url, telegram)
        threading.Thread(target=control.serve_forever, daemon=True).start()
        print(
            f"hub_stack ready: api {api_url}, fake github {github.url}, fake s3 {s3.endpoint}, db {db.name}, "
            f"log {log_path}",
            flush=True,
        )
        while not stopping.wait(0.5):
            if proc.poll() is not None:
                print(f"hub_stack: hub serve exited with {proc.returncode}, see {log_path}", file=sys.stderr)
                return 1
        return 0
    finally:
        if control is not None:
            control.shutdown()
            control.server_close()
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        github.stop()
        if telegram_server is not None:
            telegram_server.shutdown()
            telegram_server.server_close()
        resources.close()
        drop_database(admin_dsn, db)
        print(f"hub_stack stopped, dropped {db.name}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
