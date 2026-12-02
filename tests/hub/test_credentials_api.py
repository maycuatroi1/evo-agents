"""The leases of a run: POST and DELETE /v1/worker/runs/{id}/credentials, and the hub giving them back by itself when
a run leaves the held states, when the reaper ends it and when its worker is revoked
(``evo_agents.hub.server.credentials``).

The checks step 6 of the worker-credentials plan names: another worker's run and a run that ended are refused; a
machine token and a web session get 403; a secret bound to a worker goes to that worker only; an SSH origin on GitLab
is covered by an https url_prefix; a run that ends and a run the reaper ends make the fake GitHub receive DELETE
/installation/token; revoking a worker revokes every lease still out; and no audit row holds a value. Around them: the
token covers the run's repos alone, asking again keeps the leases until the GitHub token nears its end, the worker
gives its leases back, a GitHub outage leaves the revocation to the reaper, the hub without its key or its App says
why, and the pruning drops the sealed tokens past their end. A run's model account is one of the account pool of its
agent (plan agent-dedicated-pools), which ``account_pool`` gives the project's default agent here."""

import functools
import json
import logging
import secrets
from datetime import UTC, datetime, timedelta

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select, update

from evo_agents.hub.credentials import requests as credential_requests
from evo_agents.hub.credentials.core import GITHUB_TOKEN_REFRESH_SECONDS, Lease
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.app import create_app
from evo_agents.hub.server.credentials.models.leases import GITHUB_GIT_USERNAME
from evo_agents.hub.server.credentials.models.sealing import KEY_BYTES, Sealed, Sealer, lease_aad
from evo_agents.hub.server.runs.service import reaper as run_reaper
from evo_agents.hub.tables import core as tables
from tests.hub.account_pool_setup import give_account_pool
from tests.hub.fake_github import Account
from tests.hub.live import ADMIN, bearer, sql, table_dump
from tests.hub.test_plans import registration as plans_registration
from tests.hub.test_runs import PROJECT, PROTOCOL, add_worker, claim, expire, moved, report, state_of, steady
from tests.hub.test_web_auth import cookie, csrf_for, web_sign_in

PLAN = "credentials-smoke"
ADMIN_ID, OWNER, OWNER_ID, OTHER, OTHER_ID = 302, "owner", 501, "someone-else", 502
MINE, THEIRS = "maycuatroi1", "heron-team"
ORIGINS = {
    "evo-agents": f"https://github.com/{MINE}/evo-agents.git",
    "lumen-identity": f"git@github.com:{THEIRS}/lumen-identity.git",
    "lumen-kb-docs": "git@gitlab.lumenops.example:fir-gb-lumen/lumen-kb-docs.git",
    "notes": None,
}
STEPS = {"evo-agents": 1, "lumen-kb-docs": 2, "lumen-identity": 3, "notes": 4}
# The hub dispatches no run on a repo the project lists no origin for: notes has one at dispatch, on a host nothing
# covers, and a test that needs it without one registers ORIGINS again once its run is out.
DISPATCHED = {**ORIGINS, "notes": "https://notes.example.org/team/notes.git"}
CHECKOUTS = {f"{PROJECT}/{name}": {"path": f"/src/{name}", "branch": "main"} for name in ORIGINS}
WRITER = {"role": "writer", "max_level": "internal"}
GITLAB_KB = "https://gitlab.lumenops.example/fir-gb-lumen/lumen-kb-docs"


def sample(prefix: str = "sk-sample-") -> str:
    """A value drawn for this test, so that finding it anywhere cannot be a coincidence."""
    return prefix + secrets.token_hex(16)


@pytest.fixture(scope="module")
def app_key():
    """The GitHub App's key pair for this module: the private PEM the hub signs with, the public one the fake checks."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    ).decode()
    public = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    return private, public.decode()


def hub_config(hub_db, tmp_path, github, app_key, *, key: bool = True, app: bool = True, curator: bool = False):
    """The hub's configuration with the secrets key and the workers' App; with ``curator``, the Curator's App too,
    signing with the same key under its own ID."""
    github.app_public_key = app_key[1]
    changes = live.web_changes(github)
    if key:
        changes["secrets_key"] = secrets.token_bytes(KEY_BYTES)
    if app:
        changes |= {"github_app_id": github.app_id, "github_app_private_key": app_key[0]}
    if curator:
        github.curator_app_public_key = app_key[1]
        changes |= {"curator_app_id": github.curator_app_id, "curator_app_private_key": app_key[0]}
    return live.hub_config(hub_db, tmp_path, github, **changes)


@pytest.fixture
def config(hub_db, tmp_path, github, app_key):
    return hub_config(hub_db, tmp_path, github, app_key)


@pytest.fixture
def client(config):
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        yield client


def plan_body() -> dict:
    return {
        "id": PLAN,
        "goal": "Lease each run what it needs, and take it back.",
        "repos": [{"repo": name, "branch": "main", "status": "pending"} for name in ORIGINS],
        "steps": [
            {"id": key, "title": f"Push {repo}", "repo": repo, "what": f"a commit on {repo}", "status": "pending"}
            for repo, key in STEPS.items()
        ],
    }


def registration(origins: dict | None = None) -> dict:
    body = plans_registration()
    body["repos"] = [
        {"name": name, "path": name, **({"origin": origin} if origin else {})}
        for name, origin in (origins or ORIGINS).items()
    ]
    return body


def members(client, github) -> dict:
    """The project with its four repos, where owner and someone-else are writers, and the plan pushed by owner: the
    headers of the owner, the other member and a hub admin."""
    headers = {
        "admin": bearer(live.sign_in(client, github, ADMIN, ADMIN_ID)["token"]),
        "owner": bearer(live.sign_in(client, github, OWNER, OWNER_ID)["token"]),
        "other": bearer(live.sign_in(client, github, OTHER, OTHER_ID)["token"]),
    }
    registered = client.put(f"/v1/projects/{PROJECT}", json=registration(DISPATCHED), headers=headers["admin"])
    assert registered.status_code == 200, registered.text
    for login in (OWNER, OTHER):
        response = client.put(f"/v1/admin/projects/{PROJECT}/grants/{login}", json=WRITER, headers=headers["admin"])
        assert response.status_code == 200, response.text
    pushed = client.put(f"/v1/projects/{PROJECT}/plans/{PLAN}", json={"body": plan_body()}, headers=headers["owner"])
    assert pushed.status_code == 200, pushed.text
    return headers


@pytest.fixture
def hub(client, github) -> dict:
    return members(client, github)


def install(github, *repos: str, app: str = "workers", permissions: dict | None = None) -> int:
    """The App (``app``: workers or curator) installed on MINE for ``repos``, each of which owner may push to on
    GitHub."""
    installation = github.install(MINE, *repos, app=app, permissions=permissions)
    for repo in repos:
        github.collaborate(MINE, repo, Account(OWNER, OWNER_ID), "write")
    return installation


def worker_of(client, headers, name: str, slots: int = 1) -> dict:
    return add_worker(client, headers, name, slots=slots, checkouts=CHECKOUTS)


def put_secret(client, headers, name: str, body: dict) -> None:
    response = client.put(f"/v1/secrets/{name}", json={"projects": [PROJECT], **body}, headers=headers)
    assert response.status_code == 200, response.text


def env_secret(client, headers, name: str, env_var: str, value: str, **extra) -> None:
    put_secret(client, headers, name, {"kind": "env", "env_var": env_var, "value": value, **extra})


def git_secret(client, headers, name: str, url_prefix: str, value: str, **extra) -> None:
    put_secret(client, headers, name, {"kind": "git", "url_prefix": url_prefix, "value": value, **extra})


POOL = "main"


def account_pool(client, *names: str, owner: str = OWNER, handle: str = PROJECT, pool: str = POOL) -> None:
    """Member ``owner``'s accounts ``names`` in account pool ``pool`` of the project (each made once), the pool
    of agent ``handle`` (the project's default agent by default): a run of the agent is dispatched and claimed only
    with a pool, and is leased its accounts alone for a model variable, named ``@pool.<pool>:<name>``
    (``pool_accounts``)."""
    db = live.database_of(client)
    u, p, ap, m, s = tables.users, tables.projects, tables.account_pools, tables.account_pool_members, tables.secrets
    user_id = sql(db, select(u.c.id).where(u.c.login == owner))[0][0]
    project_id = sql(db, select(p.c.id).where(p.c.name == PROJECT))[0][0]
    found = sql(db, select(ap.c.id).where(ap.c.project_id == project_id, ap.c.name == pool))
    made = insert(ap).values(project_id=project_id, name=pool, created_by=user_id).returning(ap.c.id)
    pool_id = found[0][0] if found else sql(db, made)[0][0]
    for name in names:
        live_secret = (s.c.owner_id == user_id, s.c.name == name, s.c.deleted_at.is_(None))
        secret_id = sql(db, select(s.c.id).where(*live_secret))[0][0]
        if not sql(db, select(m.c.secret_id).where(m.c.pool_id == pool_id, m.c.secret_id == secret_id)):
            sql(db, insert(m).values(pool_id=pool_id, secret_id=secret_id, added_by=user_id))
    profiles = tables.agent_profiles
    of_agent = (profiles.c.project_id == project_id, profiles.c.handle == handle)
    sql(db, update(profiles).where(*of_agent).values(account_pool_id=pool_id))


def pooled(name: str, pool: str = POOL) -> str:
    """The name of the lease of account ``name`` of account pool ``pool``."""
    return f"@pool.{pool}:{name}"


def claimable(client, handle: str = PROJECT) -> None:
    """Agent ``handle`` (the project's default agent by default) with an account pool, unless it has one already
    (``give_account_pool``): its runs are dispatched and claimed only then. Its account is the hub admin's, apart from
    the members' accounts, and does not open with this hub's key: no run is leased it."""
    db = live.database_of(client)
    p, ap = tables.projects, tables.agent_profiles
    held = select(ap.c.account_pool_id).join_from(ap, p, p.c.id == ap.c.project_id)
    if sql(db, held.where(p.c.name == PROJECT, ap.c.handle == handle))[0][0] is None:
        give_account_pool(db, PROJECT, handle, ADMIN)


def step_run(client, headers, repo: str, worker: dict, **extra) -> int:
    """A run of the step on ``repo``, claimed by ``worker`` (a node of the pool of the run's agent)."""
    body = {"plan_id": PLAN, "steps": [STEPS[repo]], **extra}
    response = client.post(f"/v1/projects/{PROJECT}/runs", json=body, headers=headers)
    assert response.status_code == 201, response.text
    run_id = response.json()[0]["id"]
    assert claim(client, worker)["id"] == run_id
    return run_id


def plan_run(client, headers, worker: dict) -> int:
    """A plan run over the four repos, claimed by ``worker`` (a node of the pool of the project's default agent)."""
    body = {"plan_id": PLAN}
    response = client.post(f"/v1/projects/{PROJECT}/plan-runs", json=body, headers=headers)
    assert response.status_code == 201, response.text
    run = claim(client, worker)
    assert run["id"] == response.json()["id"] and run["kind"] == "plan"
    return run["id"]


def ask(client, headers: dict, run_id: int):
    return client.post(f"/v1/worker/runs/{run_id}/credentials", headers=headers)


def leased(client, worker: dict, run_id: int) -> dict:
    response = ask(client, worker["headers"], run_id)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def give_back(client, headers: dict, run_id: int):
    return client.delete(f"/v1/worker/runs/{run_id}/credentials", headers=headers)


def by_name(answer: dict) -> dict:
    return {lease["name"]: lease for lease in answer["leases"]}


def missing(answer: dict) -> dict:
    return {item["repo"]: (item["origin"], item["reason"]) for item in answer["missing"]}


def revoked_at_github(github) -> list[str]:
    """The tokens the fake GitHub was asked to revoke, in order."""
    return [r.headers["authorization"].partition(" ")[2] for r in github.calls("/installation/token")]


def leases_of(db, run_id: int) -> list[tuple]:
    """(id, provider, secret name, target, revoked, sealed, external_id) of each lease of the run."""
    leases, owned = tables.credential_leases, tables.secrets
    return sql(
        db,
        select(
            leases.c.id,
            leases.c.provider,
            owned.c.name,
            leases.c.target,
            leases.c.revoked_at.is_not(None),
            leases.c.sealed_value.is_not(None),
            leases.c.external_id,
        )
        .join_from(leases, owned, owned.c.id == leases.c.secret_id, isouter=True)
        .where(leases.c.run_id == run_id)
        .order_by(leases.c.id),
    )


def secret_ids(db, *names: str, owner: str = OWNER) -> str:
    """The ids of ``owner``'s live secrets ``names``, as an audit row lists them: ``12,15``."""
    owned, users = tables.secrets, tables.users
    rows = sql(
        db,
        select(owned.c.id)
        .join_from(owned, users, users.c.id == owned.c.owner_id)
        .where(users.c.login == owner, owned.c.name.in_(names), owned.c.deleted_at.is_(None))
        .order_by(owned.c.id),
    )
    assert len(rows) == len(names), (names, rows)
    return ",".join(str(row[0]) for row in rows)


def audit_rows(db, action: str) -> list[tuple]:
    audit, users, projects = tables.audit, tables.users, tables.projects
    return sql(
        db,
        select(audit.c.target, users.c.login, projects.c.name, audit.c.token_id.is_not(None))
        .join_from(audit, users, users.c.id == audit.c.actor_id, isouter=True)
        .outerjoin(projects, projects.c.id == audit.c.project_id)
        .where(audit.c.action == action)
        .order_by(audit.c.id),
    )


def count_leases(db, *where) -> list[tuple]:
    leases = tables.credential_leases
    return sql(db, select(func.count()).select_from(leases).where(*where))


def reap(client) -> dict:
    state = client.app.state
    reaper = functools.partial(run_reaper.recover_runs, state.engine, sealer=state.sealer, github_app=state.github_app)
    return client.portal.call(reaper)


# What a run gets


def test_a_run_gets_its_owners_secrets_and_an_app_token_for_its_own_github_repos(client, hub, github, hub_db, config):
    install(github, "evo-agents", "agent-skills")
    oauth, glpat, theirs = sample("oauth-"), sample("glpat-"), sample("other-")
    env_secret(client, hub["owner"], "claude-oauth", "CLAUDE_CODE_OAUTH_TOKEN", oauth)
    account_pool(client, "claude-oauth")  # the model account comes from the account pool of the run's agent
    git_secret(client, hub["owner"], "gitlab-kb", GITLAB_KB, glpat)
    env_secret(client, hub["other"], "openai", "OPENAI_API_KEY", theirs)  # another member's, for the same project
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = plan_run(client, hub["owner"], worker)
    # the project no longer lists the origin of notes once the run is out
    assert client.put(f"/v1/projects/{PROJECT}", json=registration(), headers=hub["admin"]).status_code == 200

    answer = leased(client, worker, run_id)
    leases = by_name(answer)
    assert set(leases) == {pooled("claude-oauth"), "gitlab-kb", f"github-app:{MINE}"}
    env, git, app = leases[pooled("claude-oauth")], leases["gitlab-kb"], leases[f"github-app:{MINE}"]
    assert (env["kind"], env["provider"], env["env_var"], env["value"]) == (
        "env",
        "secret",
        "CLAUDE_CODE_OAUTH_TOKEN",
        oauth,
    )
    assert (env["url_prefix"], env["username"], env["expires_at"]) == (None, None, None)
    assert (git["kind"], git["url_prefix"], git["username"], git["value"]) == ("git", GITLAB_KB, "oauth2", glpat)
    assert (app["kind"], app["provider"], app["url_prefix"], app["username"]) == (
        "git",
        "github-app",
        f"https://github.com/{MINE}",
        GITHUB_GIT_USERNAME,
    )
    expires = datetime.fromisoformat(app["expires_at"])
    assert timedelta(minutes=55) < expires - datetime.now(UTC) <= timedelta(hours=1)
    # the token opens the run's repo of that owner, and not another repo the App is installed on
    assert github.covers(app["value"], MINE, "evo-agents")
    assert not github.covers(app["value"], MINE, "agent-skills")
    (asked,) = github.calls("/app/installations/1001/access_tokens")
    assert json.loads(asked.body)["repositories"] == ["evo-agents"]
    assert theirs not in json.dumps(answer)

    # each repo nothing covers comes back with its origin and why
    assert missing(answer) == {
        "lumen-identity": (ORIGINS["lumen-identity"], f"the GitHub App is not installed on {THEIRS}/lumen-identity"),
        "notes": (None, f"project {PROJECT} lists no origin for notes"),
    }
    # the daemon reads the leases with the shared model, whose repr leaves the value out
    for lease in answer["leases"]:
        read = Lease.from_json(lease)
        assert read.value == lease["value"] and lease["value"] not in repr(read)

    rows = {row[2] or row[1]: row for row in leases_of(hub_db, run_id)}
    assert rows["claude-oauth"][1:] == ("secret", "claude-oauth", "CLAUDE_CODE_OAUTH_TOKEN", False, False, None)
    assert rows["gitlab-kb"][1:] == ("secret", "gitlab-kb", GITLAB_KB, False, False, None)
    lease_id = rows["github-app"][0]
    target = f"https://github.com/{MINE}/evo-agents"
    assert rows["github-app"][1:] == ("github-app", None, target, False, True, "1001")
    # the token is kept sealed under its lease's id, for the revocation
    leases = tables.credential_leases
    ((sealed, nonce, key_id),) = sql(
        hub_db, select(leases.c.sealed_value, leases.c.nonce, leases.c.key_id).where(leases.c.id == lease_id)
    )
    assert Sealer(config.secrets_key).open(Sealed(sealed, nonce, key_id), lease_aad(lease_id)) == app["value"]

    repos = "evo-agents,lumen-identity,lumen-kb-docs,notes"
    secrets = secret_ids(hub_db, "gitlab-kb")  # by id: their names are the owner's
    account = f"{secret_ids(hub_db, 'claude-oauth')}@pool.{POOL}"  # the pool's account, by id and pool
    target = f"{PROJECT}/{PLAN} run:{run_id} secrets={secrets} github-app={MINE} repos={repos} agent-accounts={account}"
    assert audit_rows(hub_db, "credential.lease") == [(target, OWNER, PROJECT, True)]


def test_a_repo_of_an_account_the_owner_cannot_push_to_gets_no_app_token(client, hub, github, hub_db):
    """A project's admin can register any origin: one naming another GitHub account, on which the App is installed,
    gets no token unless the run's owner may push to that repo on GitHub."""
    github.install(THEIRS, "lumen-identity")
    github.accounts[OWNER] = OWNER_ID
    claimable(client)
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = step_run(client, hub["owner"], "lumen-identity", worker)

    answer = leased(client, worker, run_id)
    assert answer["leases"] == []
    assert missing(answer) == {
        "lumen-identity": (
            ORIGINS["lumen-identity"],
            f"{OWNER} cannot push to {THEIRS}/lumen-identity on GitHub: their role there is none, and pushing needs write",
        )
    }
    assert leases_of(hub_db, run_id) == []
    # the token made to ask GitHub opened the repo: it was revoked, and is in no lease
    (made,) = github.app_tokens
    assert revoked_at_github(github) == [made] and not github.covers(made, THEIRS, "lumen-identity")
    (target, *_), *_ = audit_rows(hub_db, "credential.lease")
    assert target.endswith(" github-app=- repos=lumen-identity")

    for role, covered in (("read", False), ("triage", False), ("write", True)):
        github.collaborate(THEIRS, "lumen-identity", Account(OWNER, OWNER_ID), role)
        answer = leased(client, worker, run_id)
        assert (f"github-app:{THEIRS}" in by_name(answer)) is covered, role
    token = by_name(answer)[f"github-app:{THEIRS}"]["value"]
    assert github.covers(token, THEIRS, "lumen-identity")


def test_an_ssh_origin_on_gitlab_is_covered_by_an_https_url_prefix_the_longest_first(client, hub, hub_db, github):
    group = sample("glpat-")
    git_secret(client, hub["owner"], "gitlab-host", "https://gitlab.lumenops.example", sample("glpat-"))
    git_secret(client, hub["owner"], "gitlab-group", "https://gitlab.lumenops.example/fir-gb-lumen", group)
    git_secret(client, hub["owner"], "gitlab-near", "https://gitlab.lumenops.example/fir-gb", sample("glpat-"))
    git_secret(
        client,
        hub["owner"],
        "gitlab-agents",
        "https://gitlab.lumenops.example/fir-gb-lumen/lumen-cloud-agents",
        sample(),
    )
    claimable(client)
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = step_run(client, hub["owner"], "lumen-kb-docs", worker)

    answer = leased(client, worker, run_id)
    assert list(by_name(answer)) == ["gitlab-group"] and answer["missing"] == []
    assert by_name(answer)["gitlab-group"]["value"] == group
    assert [row[2:4] for row in leases_of(hub_db, run_id)] == [("gitlab-group", GITLAB_KB)]

    # the other SSH form, with a port of SSH, is the same origin; a host the secrets do not name is not
    for origin, covered in (
        ("ssh://git@gitlab.lumenops.example:2222/fir-gb-lumen/lumen-kb-docs.git", True),
        ("https://GitLab.lumenops.example/fir-gb-lumen/lumen-kb-docs.git/", True),
        ("git@gitlab.example.org:fir-gb-lumen/lumen-kb-docs.git", False),
    ):
        body = registration({**ORIGINS, "lumen-kb-docs": origin})
        assert client.put(f"/v1/projects/{PROJECT}", json=body, headers=hub["admin"]).status_code == 200
        answer = leased(client, worker, run_id)
        assert ("gitlab-group" in by_name(answer)) is covered, origin
        if not covered:
            assert missing(answer) == {
                "lumen-kb-docs": (origin, f"no git secret of {OWNER} bound to project {PROJECT} covers {origin}")
            }
    assert not github.calls("/app/installations/1001/access_tokens")  # nothing here is on github.com


def test_a_secret_bound_to_a_worker_goes_to_that_worker_alone(client, hub, hub_db):
    claimable(client)
    box, desk = worker_of(client, hub["owner"], "box"), worker_of(client, hub["owner"], "desk")
    values = {name: sample(f"{name}-") for name in ("everywhere", "box-api", "box-only", "stale", "theirs")}
    env_secret(client, hub["owner"], "everywhere", "API_TOKEN", values["everywhere"])
    env_secret(client, hub["owner"], "box-api", "API_TOKEN", values["box-api"], workers=["box"])
    env_secret(client, hub["owner"], "box-only", "BOX_TOKEN", values["box-only"], workers=["box"])
    env_secret(client, hub["owner"], "stale", "STALE_TOKEN", values["stale"])
    stale = update(tables.secrets).values(expires_at=func.now() - timedelta(minutes=1))
    sql(hub_db, stale.where(tables.secrets.c.name == "stale"))
    env_secret(client, hub["other"], "theirs", "THEIR_TOKEN", values["theirs"])
    on_box = step_run(client, hub["owner"], "notes", box)
    on_desk = step_run(client, hub["owner"], "lumen-kb-docs", desk)

    # on its own worker a secret wins over one of the same variable bound to any worker
    box_leases = by_name(leased(client, box, on_box))
    assert {name: lease["env_var"] for name, lease in box_leases.items()} == {
        "box-api": "API_TOKEN",
        "box-only": "BOX_TOKEN",
    }
    assert box_leases["box-api"]["value"] == values["box-api"]
    desk_leases = by_name(leased(client, desk, on_desk))
    assert {name: lease["value"] for name, lease in desk_leases.items()} == {"everywhere": values["everywhere"]}


# Who may ask


def test_another_workers_run_and_a_run_that_ended_are_refused(client, hub, hub_db):
    env_secret(client, hub["owner"], "claude-oauth", "CLAUDE_CODE_OAUTH_TOKEN", sample())
    account_pool(client, "claude-oauth")
    box, desk = worker_of(client, hub["owner"], "box"), worker_of(client, hub["owner"], "desk")
    run_id = step_run(client, hub["owner"], "notes", box)
    for response in (ask(client, desk["headers"], run_id), give_back(client, desk["headers"], run_id)):
        assert response.status_code == 404, response.text
    queued = client.post(
        f"/v1/projects/{PROJECT}/runs", json={"plan_id": PLAN, "steps": [2]}, headers=hub["owner"]
    ).json()[0]["id"]
    for unheld in (queued, 999_999):
        refused = ask(client, box["headers"], unheld)
        assert refused.status_code == 404 and "does not hold run" in refused.json()["message"]
    assert leases_of(hub_db, run_id) == []

    assert len(leased(client, box, run_id)["leases"]) == 1
    assert report(client, box, run_id, "failed", error="the agent gave up").status_code == 200
    refused = ask(client, box["headers"], run_id)
    assert refused.status_code == 404 and "does not hold run" in refused.json()["message"]
    # giving back is the worker's to do whatever the run's state; nothing is out any more
    given = give_back(client, box["headers"], run_id)
    assert given.status_code == 200 and given.json() == {"revoked": 0}
    assert [row[4] for row in leases_of(hub_db, run_id)] == [True]
    assert len(audit_rows(hub_db, "credential.lease")) == 1


def test_a_member_whose_writer_grant_goes_gets_no_lease_and_loses_the_ones_out(client, hub, github, hub_db):
    install(github, "evo-agents")
    env_secret(client, hub["owner"], "claude-oauth", "CLAUDE_CODE_OAUTH_TOKEN", sample())
    env_secret(client, hub["other"], "their-oauth", "CLAUDE_CODE_OAUTH_TOKEN", sample())
    account_pool(client, "claude-oauth")
    account_pool(client, "their-oauth", owner=OTHER)  # the pool's next turn goes to someone-else's run
    worker = worker_of(client, hub["owner"], "mac-mini", slots=2)
    run_id = step_run(client, hub["owner"], "evo-agents", worker)
    token = by_name(leased(client, worker, run_id))[f"github-app:{MINE}"]["value"]
    theirs = worker_of(client, hub["other"], "their-box")
    their_run = step_run(client, hub["other"], "notes", theirs)
    assert len(leased(client, theirs, their_run)["leases"]) == 1

    # The admin takes owner's grant away: the leases of owner's runs in the project go back, the token is revoked.
    grant = f"/v1/admin/projects/{PROJECT}/grants/{OWNER}"
    assert client.delete(grant, headers=hub["admin"]).status_code == 204
    assert [(row[4], row[5]) for row in leases_of(hub_db, run_id)] == [(True, False), (True, False)]
    assert revoked_at_github(github) == [token] and not github.covers(token, MINE, "evo-agents")
    secrets = secret_ids(hub_db, "claude-oauth", owner=OWNER)
    target = f"{PROJECT}/{PLAN}#1 run:{run_id} leases=2 secrets={secrets} github-app=1 by=grant-deleted"
    assert audit_rows(hub_db, "credential.revoke") == [(target, ADMIN, PROJECT, True)]
    assert [row[4] for row in leases_of(hub_db, their_run)] == [False], "another member's run keeps its leases"

    # The run is still held by the worker, which asks again: refused while owner holds no writer.
    refused = ask(client, worker["headers"], run_id)
    assert refused.status_code == 403, refused.text
    assert refused.json()["message"] == (
        f"{OWNER}, who dispatched run {run_id}, no longer holds the writer role on project {PROJECT}: the run gets "
        "no credentials"
    )
    assert len(leases_of(hub_db, run_id)) == 2 and len(github.calls("/app/installations/1001/access_tokens")) == 1
    assert give_back(client, worker["headers"], run_id).json() == {"revoked": 0}, "giving back is never refused"

    # Back as writer, then lowered to reader: the same.
    put = {"role": "writer", "max_level": "internal"}
    assert client.put(grant, json=put, headers=hub["admin"]).status_code == 200
    again = by_name(leased(client, worker, run_id))
    assert set(again) == {pooled("claude-oauth"), f"github-app:{MINE}"}
    assert client.put(grant, json={**put, "role": "reader"}, headers=hub["admin"]).status_code == 200
    assert [row[4] for row in leases_of(hub_db, run_id)] == [True] * 4
    assert audit_rows(hub_db, "credential.revoke")[-1][0].endswith(" by=grant-reader")
    assert ask(client, worker["headers"], run_id).status_code == 403
    assert revoked_at_github(github)[-1] == again[f"github-app:{MINE}"]["value"]
    # raising a grant takes nothing back
    assert client.put(grant, json=put, headers=hub["admin"]).status_code == 200
    assert len(audit_rows(hub_db, "credential.revoke")) == 2


def test_machine_tokens_and_web_sessions_get_403_and_a_daemon_without_the_protocol_426(client, hub, github, hub_db):
    claimable(client)
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = step_run(client, hub["owner"], "notes", worker)
    session = web_sign_in(client, github, Account(OWNER, OWNER_ID))
    web = {**cookie(session), "X-Evo-CSRF": csrf_for(client, session)}
    for headers in (hub["owner"], hub["admin"], web):
        credential = {**headers, **PROTOCOL}
        for response in (ask(client, credential, run_id), give_back(client, credential, run_id)):
            assert response.status_code == 403, response.text
            assert "worker token" in response.json()["message"]
    without = {key: value for key, value in worker["headers"].items() if key != "X-Evo-Worker-Protocol"}
    assert ask(client, without, run_id).status_code == 426
    assert leases_of(hub_db, run_id) == [] and audit_rows(hub_db, "credential.lease") == []


# Asking again, and giving back


def test_asking_again_keeps_the_leases_until_the_github_token_nears_its_end(client, hub, github, hub_db):
    install(github, "evo-agents")
    env_secret(client, hub["owner"], "claude-oauth", "CLAUDE_CODE_OAUTH_TOKEN", sample())
    account_pool(client, "claude-oauth")
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = step_run(client, hub["owner"], "evo-agents", worker)
    first = by_name(leased(client, worker, run_id))
    again = by_name(leased(client, worker, run_id))
    assert {name: (lease["id"], lease["value"]) for name, lease in again.items()} == {
        name: (lease["id"], lease["value"]) for name, lease in first.items()
    }
    assert len(github.calls("/app/installations/1001/access_tokens")) == 1

    # less than GITHUB_TOKEN_REFRESH_SECONDS left: a new token in a new lease; the old one works until its end
    left = timedelta(seconds=GITHUB_TOKEN_REFRESH_SECONDS - 60)
    leases = tables.credential_leases
    sql(hub_db, update(leases).values(expires_at=func.now() + left).where(leases.c.provider == "github-app"))
    renewed = by_name(leased(client, worker, run_id))
    old, new = first[f"github-app:{MINE}"], renewed[f"github-app:{MINE}"]
    assert new["id"] != old["id"] and new["value"] != old["value"]
    assert renewed[pooled("claude-oauth")]["id"] == first[pooled("claude-oauth")]["id"]
    assert github.covers(old["value"], MINE, "evo-agents") and github.covers(new["value"], MINE, "evo-agents")
    assert len(github.calls("/app/installations/1001/access_tokens")) == 2
    assert [row[4] for row in leases_of(hub_db, run_id)] == [False, False, False]
    assert len(audit_rows(hub_db, "credential.lease")) == 3


def test_the_worker_gives_back_its_leases_and_github_revokes_the_token(client, hub, github, hub_db):
    install(github, "evo-agents")
    env_secret(client, hub["owner"], "claude-oauth", "CLAUDE_CODE_OAUTH_TOKEN", sample())
    account_pool(client, "claude-oauth")
    git_secret(client, hub["owner"], "gitlab-kb", GITLAB_KB, sample("glpat-"))
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = plan_run(client, hub["owner"], worker)
    token = by_name(leased(client, worker, run_id))[f"github-app:{MINE}"]["value"]

    given = give_back(client, worker["headers"], run_id)
    assert given.status_code == 200 and given.json() == {"revoked": 3}
    assert revoked_at_github(github) == [token]
    assert not github.covers(token, MINE, "evo-agents")
    assert [(row[4], row[5]) for row in leases_of(hub_db, run_id)] == [(True, False)] * 3
    secrets = secret_ids(hub_db, "claude-oauth", "gitlab-kb")
    target = f"{PROJECT}/{PLAN} run:{run_id} leases=3 secrets={secrets} github-app=1 by=worker"
    assert audit_rows(hub_db, "credential.revoke") == [(target, OWNER, PROJECT, True)]

    # again: nothing is out, nothing is revoked or audited
    assert give_back(client, worker["headers"], run_id).json() == {"revoked": 0}
    assert len(revoked_at_github(github)) == 1 and len(audit_rows(hub_db, "credential.revoke")) == 1
    # the run is still held: asking again leases anew, with a new token
    fresh = by_name(leased(client, worker, run_id))
    assert fresh[f"github-app:{MINE}"]["value"] != token
    assert len(leases_of(hub_db, run_id)) == 6


# The hub giving them back by itself


def test_a_run_that_ends_or_waits_in_review_gives_back_its_leases_and_github_revokes_the_token(
    client, hub, github, hub_db
):
    install(github, "evo-agents")
    env_secret(client, hub["owner"], "claude-oauth", "CLAUDE_CODE_OAUTH_TOKEN", sample())
    account_pool(client, "claude-oauth")
    worker = worker_of(client, hub["owner"], "mac-mini")
    tokens = []
    for end in ("failed", "review"):
        run_id = step_run(client, hub["owner"], "evo-agents", worker)
        tokens.append(by_name(leased(client, worker, run_id))[f"github-app:{MINE}"]["value"])
        moved(client, worker, run_id, "running")
        assert [row[4] for row in leases_of(hub_db, run_id)] == [False, False]  # still held: still leased
        if end == "failed":
            assert report(client, worker, run_id, "failed", error="verify failed").status_code == 200
        else:
            moved(client, worker, run_id, "verifying", "review", commit_sha="a" * 40)
        assert state_of(hub_db, run_id) == end
        assert revoked_at_github(github) == tokens
        assert not github.covers(tokens[-1], MINE, "evo-agents")
        assert [(row[4], row[5]) for row in leases_of(hub_db, run_id)] == [(True, False), (True, False)]
        secrets = secret_ids(hub_db, "claude-oauth")
        target = f"{PROJECT}/{PLAN}#1 run:{run_id} leases=2 secrets={secrets} github-app=1 by=run-{end}"
        assert audit_rows(hub_db, "credential.revoke")[-1] == (target, None, PROJECT, False)  # the hub's own


def test_the_reaper_revokes_the_token_of_a_run_whose_lease_ran_out_and_what_github_failed_to_take(
    client, hub, github, hub_db
):
    install(github, "evo-agents")
    claimable(client)
    worker = worker_of(client, hub["owner"], "mac-mini")
    lost = step_run(client, hub["owner"], "evo-agents", worker)
    token = by_name(leased(client, worker, lost))[f"github-app:{MINE}"]["value"]
    expire(hub_db, lost)
    assert reap(client)["lost"] == 1
    assert state_of(hub_db, lost) == "lost"
    assert revoked_at_github(github) == [token] and not github.covers(token, MINE, "evo-agents")
    assert [(row[4], row[5]) for row in leases_of(hub_db, lost)] == [(True, False)]
    target = f"{PROJECT}/{PLAN}#1 run:{lost} leases=1 secrets=- github-app=1 by=run-lost"
    assert audit_rows(hub_db, "credential.revoke") == [(target, None, PROJECT, False)]

    # GitHub failing when the run ends leaves the token sealed for the reaper's next pass
    steady(hub_db, worker)  # the worker that lost the run takes its next attempt once steady
    retry = claim(client, worker)  # the next attempt of the lost run, pinned to the same worker
    assert retry["attempt"] == 2
    failed = retry["id"]
    token = by_name(leased(client, worker, failed))[f"github-app:{MINE}"]["value"]
    github.status = 503
    assert report(client, worker, failed, "failed", error="the agent gave up").status_code == 200
    assert [(row[4], row[5]) for row in leases_of(hub_db, failed)] == [(True, True)]
    github.status = None
    assert github.covers(token, MINE, "evo-agents")
    assert reap(client) == {"lost": 0, "failed": 0, "cancelled": 0, "parked": 0}
    assert revoked_at_github(github)[-1] == token and not github.covers(token, MINE, "evo-agents")
    assert [(row[4], row[5]) for row in leases_of(hub_db, failed)] == [(True, False)]
    reap(client)  # nothing left: GitHub is not asked again
    assert revoked_at_github(github).count(token) == 2  # the 503 answer, then the revocation


def test_revoking_a_worker_revokes_every_lease_still_out(client, hub, github, hub_db):
    install(github, "evo-agents")
    env_secret(client, hub["owner"], "claude-oauth", "CLAUDE_CODE_OAUTH_TOKEN", sample())
    account_pool(client, "claude-oauth")
    git_secret(client, hub["owner"], "gitlab-kb", GITLAB_KB, sample("glpat-"))
    worker = worker_of(client, hub["owner"], "mac-mini", slots=2)
    on_github = step_run(client, hub["owner"], "evo-agents", worker)
    on_gitlab = step_run(client, hub["owner"], "lumen-kb-docs", worker)
    token = by_name(leased(client, worker, on_github))[f"github-app:{MINE}"]["value"]
    assert len(leased(client, worker, on_gitlab)["leases"]) == 2
    # a run that left the worker without a move, as an older hub could leave one, keeps its leases out
    runs = tables.runs
    sql(hub_db, update(runs).values(state="done", finished_at=func.now()).where(runs.c.id == on_github))
    # pinned to the worker, as the hub pins a chat run to its node (a dispatch names none)
    sql(hub_db, update(runs).values(pinned_worker_id=worker["id"]).where(runs.c.id == on_gitlab))

    revoked = client.post(f"/v1/workers/{worker['id']}/revoke", headers=hub["owner"])
    assert revoked.status_code == 200, revoked.text
    assert state_of(hub_db, on_gitlab) == "failed"  # pinned to the worker revoked
    leases = tables.credential_leases
    assert count_leases(hub_db, leases.c.revoked_at.is_(None)) == [(0,)]
    assert count_leases(hub_db, leases.c.sealed_value.is_not(None)) == [(0,)]
    assert revoked_at_github(github) == [token] and not github.covers(token, MINE, "evo-agents")
    both, oauth = secret_ids(hub_db, "claude-oauth", "gitlab-kb"), secret_ids(hub_db, "claude-oauth")
    assert [row[:2] for row in audit_rows(hub_db, "credential.revoke")] == [
        (f"{PROJECT}/{PLAN}#2 run:{on_gitlab} leases=2 secrets={both} github-app=0 by=run-failed", None),
        (f"{PROJECT}/{PLAN}#1 run:{on_github} leases=2 secrets={oauth} github-app=1 by=worker-revoked", OWNER),
    ]

    # revoking a worker's token revokes its worker, and its leases, the same way
    other = worker_of(client, hub["owner"], "desk")
    run_id = step_run(client, hub["owner"], "evo-agents", other)
    token = by_name(leased(client, other, run_id))[f"github-app:{MINE}"]["value"]
    assert client.delete(f"/v1/tokens/{other['token_id']}", headers=hub["owner"]).status_code == 204
    assert [(row[4], row[5]) for row in leases_of(hub_db, run_id)] == [(True, False), (True, False)]
    assert revoked_at_github(github)[-1] == token and not github.covers(token, MINE, "evo-agents")


def test_the_pruning_drops_the_sealed_tokens_past_their_end(client, hub, github, hub_db):
    install(github, "evo-agents")
    claimable(client)
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = step_run(client, hub["owner"], "evo-agents", worker)
    leased(client, worker, run_id)
    sql(
        hub_db,
        update(tables.credential_leases).values(
            issued_at=func.now() - timedelta(hours=2), expires_at=func.now() - timedelta(hours=1)
        ),
    )
    report_ = client.portal.call(run_reaper.prune_run_events, client.app.state.engine, 30)
    assert report_ == {
        "deleted": 0,
        "days": 30,
        "tokens_dropped": 1,
        "tool_outputs": 0,
        "tool_output_bytes": 0,
        "attachments": 0,
    }
    assert [(row[4], row[5]) for row in leases_of(hub_db, run_id)] == [(False, False)]
    assert report(client, worker, run_id, "failed", error="the agent gave up").status_code == 200
    assert revoked_at_github(github) == []  # a token past its end is not GitHub's to revoke any more


# A hub without its key or its App


def test_without_the_secrets_key_nothing_is_leased_and_every_repo_says_why(hub_db, tmp_path, github, app_key):
    config = hub_config(hub_db, tmp_path, github, app_key, key=False)
    install(github, "evo-agents")
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        hub = members(client, github)
        claimable(client)
        worker = worker_of(client, hub["owner"], "mac-mini")
        run_id = plan_run(client, hub["owner"], worker)
        answer = leased(client, worker, run_id)
    assert answer["leases"] == []
    assert set(missing(answer)) == set(ORIGINS)
    assert all("EVO_HUB_SECRETS_KEY" in reason for _, reason in missing(answer).values())
    assert not github.calls("/app/installations/1001/access_tokens") and leases_of(hub_db, run_id) == []
    assert len(audit_rows(hub_db, "credential.lease")) == 1


def test_without_the_github_app_the_github_repos_are_missing_with_its_variables(hub_db, tmp_path, github, app_key):
    config = hub_config(hub_db, tmp_path, github, app_key, app=False)
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        assert client.app.state.github_app is None
        hub = members(client, github)
        env_secret(client, hub["owner"], "claude-oauth", "CLAUDE_CODE_OAUTH_TOKEN", sample())
        account_pool(client, "claude-oauth")
        worker = worker_of(client, hub["owner"], "mac-mini")
        run_id = step_run(client, hub["owner"], "evo-agents", worker)
        answer = leased(client, worker, run_id)
    assert list(by_name(answer)) == [pooled("claude-oauth")]
    ((origin, reason),) = missing(answer).values()
    assert origin == ORIGINS["evo-agents"]
    assert "no GitHub App" in reason and "EVO_HUB_GITHUB_APP_ID, EVO_HUB_GITHUB_APP_PRIVATE_KEY" in reason


# The audit and the logs


def test_neither_the_audit_nor_a_log_record_nor_a_table_holds_a_value(client, hub, github, hub_db, caplog):
    caplog.set_level(logging.DEBUG)
    install(github, "evo-agents")
    values = [sample("oauth-"), sample("glpat-")]
    env_secret(client, hub["owner"], "claude-oauth", "CLAUDE_CODE_OAUTH_TOKEN", values[0])
    account_pool(client, "claude-oauth")
    git_secret(client, hub["owner"], "gitlab-kb", GITLAB_KB, values[1])
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = plan_run(client, hub["owner"], worker)
    answer = leased(client, worker, run_id)
    values.append(by_name(answer)[f"github-app:{MINE}"]["value"])
    leased(client, worker, run_id)
    assert give_back(client, worker["headers"], run_id).status_code == 200
    trail = client.get("/v1/admin/audit", params={"action": "credential.lease"}, headers=hub["admin"])
    assert trail.status_code == 200, trail.text
    revokes = client.get("/v1/admin/audit", params={"action": "credential.revoke"}, headers=hub["admin"])
    assert revokes.status_code == 200, revokes.text
    # a hub admin reads the audit, and a secret's name is its owner's alone, as GET .../runs/{id}/credentials says
    for name in ("claude-oauth", "gitlab-kb"):
        assert name not in trail.text and name not in revokes.text, "the audit names a secret by its name"
    assert f"secrets={secret_ids(hub_db, 'gitlab-kb')} " in trail.text
    assert f"agent-accounts={secret_ids(hub_db, 'claude-oauth')}@pool.{POOL}" in trail.text

    assert {"credentials leased", "credentials given back"} <= {record.getMessage() for record in caplog.records}
    logged = caplog.text + "\n".join(f"{record.getMessage()} {vars(record)!r}" for record in caplog.records)
    stored = table_dump(hub_db) + trail.text
    for value in values:
        assert value not in logged, "a leased value reached a log record"
        assert value not in stored, "a leased value reached a table or the audit"


# The hub answers a credential request its owner's secret covers (``credential_resolver``)

RESOLVED = "NORTHWIND_DEPLOY_KEY"  # the variable the run asks for
ELSEWHERE = "lumen-ops"  # another project of the owner's


def resolver_run(client, hub, worker: dict, request: dict) -> tuple[int, dict]:
    """A plan run of the owner's, claimed and running on ``worker``, that asked for ``request``: (its id, the
    decision the ask answered with)."""
    claimable(client)
    dispatched = client.post(f"/v1/projects/{PROJECT}/plan-runs", json={"plan_id": PLAN}, headers=hub["owner"])
    assert dispatched.status_code == 201, dispatched.text
    run_id = claim(client, worker)["id"]
    moved(client, worker, run_id, "running", session_id="0199a3c1-0000-7000-8000-00000000000e")
    question = {"category": "credential", "question": "The deploy needs its key.", "credential_request": request}
    asked = client.post(f"/v1/worker/runs/{run_id}/decisions", json=question, headers=worker["headers"])
    assert asked.status_code == 201, asked.text
    return run_id, asked.json()


def resolver_inbox(client, worker: dict, run_id: int) -> list[dict]:
    response = client.post(f"/v1/worker/runs/{run_id}/inbox", json={}, headers=worker["headers"])
    assert response.status_code == 200, response.text
    return response.json()["messages"]


def resolver_notices(db, decision_id: int) -> list[tuple]:
    """(kind, notice kind, title) of each notification that names decision ``decision_id``: a decision by its column,
    a notice by its details."""
    n = tables.notifications
    names = (n.c.decision_id == decision_id) | (n.c.details["decision_id"].as_integer() == decision_id)
    return sql(db, select(n.c.kind, n.c.notice_kind, n.c.title).where(names).order_by(n.c.id))


def resolver_pref(client, headers, **classes) -> None:
    response = client.put("/v1/autonomy/prefs", json={"level": "A5", "classes": classes}, headers=headers)
    assert response.status_code == 200, response.text


def resolver_elsewhere(client, hub, value: str) -> None:
    """The owner's secret northwind for RESOLVED, bound to project ELSEWHERE alone, where they write too."""
    body = registration(DISPATCHED)
    body["harness"] = {**body["harness"], "name": ELSEWHERE}
    assert client.put(f"/v1/projects/{ELSEWHERE}", json=body, headers=hub["admin"]).status_code == 200
    granted = client.put(f"/v1/admin/projects/{ELSEWHERE}/grants/{OWNER}", json=WRITER, headers=hub["admin"])
    assert granted.status_code == 200, granted.text
    env_secret(client, hub["owner"], "northwind", RESOLVED, value, projects=[ELSEWHERE])


def resolver_values_kept(db, caplog, value: str, *texts: str) -> None:
    """``value`` is in no table but sealed, no log record and none of ``texts`` (criterion a6)."""
    logged = caplog.text + "\n".join(f"{record.getMessage()} {vars(record)!r}" for record in caplog.records)
    assert value not in table_dump(db), "a value reached a table"
    assert value not in logged, "a value reached a log record"
    for text in texts:
        assert value not in text


def test_resolver_answers_a_request_the_runs_leased_secret_covers_and_notifies_the_owner(client, hub, hub_db, caplog):
    caplog.set_level(logging.DEBUG)
    value = sample("northwind-")
    env_secret(client, hub["owner"], "northwind", RESOLVED, value)
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id, asked = resolver_run(client, hub, worker, {"env_var": RESOLVED})
    assert (asked["state"], asked["answered_by"], asked["answer_option"]) == ("answered", None, "found")
    assert [option["key"] for option in asked["options"]] == ["found", "value", "refuse"]
    assert "northwind" in asked["options"][0]["label"] and "northwind" in asked["answer_text"]
    assert credential_requests.ENV_COMMAND in asked["answer_text"]
    # the run's inbox holds the answer, as an owner's would: the worker takes the run's leases again
    (message,) = resolver_inbox(client, worker, run_id)
    assert message["decision_id"] == asked["id"] and message["text"].startswith(f"Answer to decision #{asked['id']}")
    assert by_name(leased(client, worker, run_id))["northwind"]["value"] == value
    # the owner gets a notice, not a decision to answer
    assert [row[:2] for row in resolver_notices(hub_db, asked["id"])] == [("notice", runs.AUTONOMY_DECISION_CATEGORY)]
    (target,) = [row[0] for row in audit_rows(hub_db, "decision.answer")]
    assert target.endswith(f"decision:{asked['id']} run:{run_id} option=found by=hub")
    assert audit_rows(hub_db, "secret.bind") == [], "a bound secret is not bound again"
    resolver_values_kept(hub_db, caplog, value, json.dumps(asked))


def test_resolver_binds_an_unbound_secret_when_k12_is_auto_and_audits_the_binding(client, hub, hub_db, caplog):
    caplog.set_level(logging.DEBUG)
    resolver_pref(client, hub["owner"], K12="auto")
    value = sample("northwind-")
    resolver_elsewhere(client, hub, value)
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id, before = resolver_run(client, hub, worker, {"env_var": "OTHER_KEY"})
    assert before["state"] == "open", "a secret of another variable answers nothing"
    assert "northwind" not in by_name(leased(client, worker, run_id))
    asked = client.post(
        f"/v1/worker/runs/{run_id}/decisions",
        json={"category": "credential", "question": "The key, now.", "credential_request": {"env_var": RESOLVED}},
        headers=worker["headers"],
    )
    assert asked.status_code == 201, asked.text
    asked = asked.json()
    assert (asked["state"], asked["answered_by"], asked["answer_option"]) == ("answered", None, "found")
    (bind,) = audit_rows(hub_db, "secret.bind")
    assert bind[0] == f"secret:{secret_ids(hub_db, 'northwind')} run:{run_id} decision:{asked['id']} by=hub"
    listed = {secret["name"]: secret for secret in client.get("/v1/secrets", headers=hub["owner"]).json()}
    assert sorted(listed["northwind"]["projects"]) == sorted([ELSEWHERE, PROJECT]), "its other binding kept"
    assert by_name(leased(client, worker, run_id))["northwind"]["value"] == value
    assert any(row[1] == runs.AUTONOMY_DECISION_CATEGORY for row in resolver_notices(hub_db, asked["id"]))
    resolver_values_kept(hub_db, caplog, value, json.dumps(asked))


def test_resolver_asks_the_owner_naming_the_secret_and_its_bind_command_when_k12_is_not_auto(
    client, hub, hub_db, caplog
):
    caplog.set_level(logging.DEBUG)
    resolver_pref(client, hub["owner"], K12="ask")
    value = sample("northwind-")
    resolver_elsewhere(client, hub, value)
    worker = worker_of(client, hub["owner"], "mac-mini")
    body = {"runtimes": worker["runtimes"], "checkouts": worker["checkouts"], "free_slots": 1}
    features = {**body, "features": [runs.AUTONOMY, runs.AGENT_PROFILES]}
    assert client.post("/v1/worker/heartbeat", json=features, headers=worker["headers"]).status_code == 200
    run_id, asked = resolver_run(client, hub, worker, {"env_var": RESOLVED})
    assert (asked["state"], asked["answer_option"]) == ("open", None)
    assert [option["key"] for option in asked["options"]] == ["found", "value", "refuse"]
    assert "northwind" in asked["context"] and f"--option found --project {PROJECT}" in asked["context"]
    assert audit_rows(hub_db, "secret.bind") == [] and resolver_inbox(client, worker, run_id) == []
    # the owner binds it from the Inbox: the run is leased it, the value given again nowhere
    answered = client.post(
        f"/v1/projects/{PROJECT}/decisions/{asked['id']}/answer", json={"option": "found"}, headers=hub["owner"]
    )
    assert answered.status_code == 200, answered.text
    (bind,) = audit_rows(hub_db, "secret.bind")
    assert bind[0].endswith(f"decision:{asked['id']} by=owner") and bind[1] == OWNER
    assert by_name(leased(client, worker, run_id))["northwind"]["value"] == value
    (message,) = resolver_inbox(client, worker, run_id)
    assert message["decision_id"] == asked["id"] and "northwind" in message["text"]
    resolver_values_kept(hub_db, caplog, value, json.dumps(asked), answered.text)


def test_resolver_leaves_a_request_for_a_hub_account_to_the_owner(client, hub, hub_db):
    env_secret(client, hub["owner"], "northwind", RESOLVED, sample("northwind-"))
    worker = worker_of(client, hub["owner"], "mac-mini")
    _, asked = resolver_run(client, hub, worker, {"env_var": RESOLVED, "hub_account": True})
    assert asked["state"] == "open" and [option["key"] for option in asked["options"]] == [
        "both",
        "value",
        "as_me",
        "refuse",
    ]
    assert "northwind" in asked["context"]
    assert all(row[0] != "notice" for row in resolver_notices(hub_db, asked["id"])), "the owner decides it"
