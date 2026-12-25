"""The leases of a run: what its worker gets of the owner's secrets and of the hub's GitHub App."""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.credentials.core import (
    GITHUB_HOST,
    Lease,
    github_permissions,
    github_pull_requests,
    github_workflows,
    matches,
    normalize_origin,
)
from evo_agents.hub.server import audit
from evo_agents.hub.server.accounts.service.choice import choose_accounts, fail_over_relogin
from evo_agents.hub.server.accounts.service.refresh import refresh_due
from evo_agents.hub.server.autonomy.service import lease as lease_autonomy
from evo_agents.hub.server.base.errors import NotFound
from evo_agents.hub.server.credentials.models.leases import (
    GITHUB_GIT_USERNAME,
    NO_APP,
    NO_CURATOR_APP,
    NO_KEY,
    Credentials,
    GivenBack,
    MissingOrigin,
    RunRepoSource,
)
from evo_agents.hub.server.credentials.models.sealing import (
    Sealer,
    Unsealable,
    agent_secret_aad,
    lease_aad,
    secret_aad,
)
from evo_agents.hub.server.credentials.repository import leases as repository
from evo_agents.hub.server.credentials.service.share_leases import end_unlent, note_refusals
from evo_agents.hub.server.credentials.service.survey import LeaseRun, LeaseSecret, Survey, origins_text, survey_run
from evo_agents.hub.server.forge.client.github_app import GitHubApp, InstallationToken, Pusher
from evo_agents.hub.server.forge.models.github import GitHubUnavailable
from evo_agents.hub.server.gateway.service import leases as gateway_leases
from evo_agents.hub.server.gateway.service import sync as gateway_sync
from evo_agents.hub.server.lease_ending import end_leases, revoke_tokens, revoker
from evo_agents.hub.server.runs.service import access as run_access
from evo_agents.hub.server.runs.service.claims import worker_of
from evo_agents.hub.server.security import Principal

log = logging.getLogger(__name__)


def _secret_lease(lease_id: int, secret: LeaseSecret, value: str) -> Lease:
    return Lease(
        lease_id,
        secret.kind,
        "secret",
        secret.lease_name,
        env_var=secret.env_var,
        url_prefix=secret.url_prefix,
        username=secret.username,
        value=value,
        expires_at=secret.expires_at,
    )


def _token_lease(lease_id: int, owner: str, token: str, expires_at: datetime, repo: str | None = None) -> Lease:
    return Lease(
        lease_id,
        "git",
        "github-app",
        f"github-app:{owner}",
        url_prefix=f"https://{GITHUB_HOST}/{owner}" + (f"/{repo}" if repo else ""),
        username=GITHUB_GIT_USERNAME,
        value=token,
        expires_at=expires_at,
    )


async def _lease_secrets(conn: AsyncConnection, survey: Survey, worker_id: int, sealer: Sealer) -> list[Lease]:
    held = await repository.held_secret_leases(conn, survey.run.id, worker_id)
    survey.env = await choose_accounts(  # pyright: ignore[reportAttributeAccessIssue]
        conn,
        survey.run,  # pyright: ignore[reportArgumentType]
        survey.secrets,  # pyright: ignore[reportArgumentType]
        {secret_id for secret_id, _ in held},
        survey.ended,
        survey.off_charter,
    )
    chosen: list[tuple[LeaseSecret, str]] = [(secret, secret.env_var) for secret in survey.env]  # pyright: ignore[reportAssignmentType]
    for secret in dict.fromkeys(survey.git.values()):
        origins = [survey.origins[repo] for repo, found in survey.git.items() if found == secret]
        chosen.append((secret, origins_text(normalize_origin(origin) for origin in origins)))  # pyright: ignore[reportArgumentType]
    leases = []
    for secret, target in chosen:
        try:
            aad = (
                secret_aad(secret.owner_id, secret.name, secret.kind)
                if secret.owner_id is not None
                else agent_secret_aad(secret.profile_id, secret.name)  # pyright: ignore[reportArgumentType]
            )
            value = sealer.open(secret.sealed, aad)
        except Unsealable as exc:
            log.warning("a secret does not open; it is not leased", extra={"secret": secret.name, "why": str(exc)})
            for repo, found in list(survey.git.items()):
                if found == secret:
                    del survey.git[repo]
                    survey.missing[repo] = f"secret {secret.name} does not open with this hub's key: set it again"
            continue
        lease_id = held.get((secret.id, target))
        if lease_id is None:
            lease_id = await repository.insert_lease(
                conn,
                run_id=survey.run.id,
                worker_id=worker_id,
                secret_id=secret.id,
                provider="secret",
                target=target,
                external_id=None,
                expires_at=secret.expires_at,
                share_id=secret.share_id,
                **survey.run.lease_columns(),
            )
        else:
            await repository.follow_end(conn, lease_id, secret.expires_at)
        leases.append(_secret_lease(lease_id, secret, value))
        survey.leased[lease_id] = secret
    await end_unlent(conn, survey.run.id, worker_id, {s.share_id for s, _ in chosen if s.share_id is not None})
    return leases


async def _lease_tokens(
    conn: AsyncConnection, survey: Survey, worker_id: int, sealer: Sealer, made: list[InstallationToken] | None
) -> list[Lease]:
    needed = {
        normalize_origin(survey.origins[repo]): owner  # pyright: ignore[reportArgumentType]
        for repo, (owner, _) in survey.github.items()
        if repo not in survey.read_only
    }
    leases = []
    if made is None:
        covered: set[str] = set()
        for held in survey.tokens:
            mine = (held.origins & needed.keys()) - covered
            if not mine:
                continue
            try:
                token = sealer.open(held.sealed, lease_aad(held.id))
            except Unsealable as exc:
                log.warning("a leased GitHub token does not open", extra={"lease_id": held.id, "why": str(exc)})
                continue
            covered |= held.origins
            leases.append(_token_lease(held.id, needed[min(mine)], token, held.expires_at))
        return leases
    for token in made:
        names = {name.lower() for name in token.repositories}
        account = token.installation.account.lower()
        repos = [
            repo for repo, (owner, name) in survey.github.items() if owner.lower() == account and name.lower() in names
        ]
        if not repos:
            repos = [repo for repo, (_, name) in survey.github.items() if name.lower() in names]
        lease_id = await repository.insert_lease(
            conn,
            run_id=survey.run.id,
            worker_id=worker_id,
            secret_id=None,
            provider="github-app",
            target=origins_text(normalize_origin(survey.origins[repo]) for repo in repos),  # pyright: ignore[reportArgumentType]
            external_id=str(token.installation.id),
            expires_at=token.expires_at,
            **survey.run.lease_columns(),
        )
        sealed = sealer.seal(token.token, lease_aad(lease_id))  # bound to the lease's id, so inserted first
        await repository.seal_lease(conn, lease_id, sealed.ciphertext, sealed.nonce, sealed.key_id)
        owner = survey.github[repos[0]][0] if repos else token.installation.account
        alone = survey.github[repos[0]][1] if repos and repos[0] in survey.read_only else None
        leases.append(_token_lease(lease_id, owner, token.token, token.expires_at, alone))
    return leases


def _covered(leases: list[Lease], origin: str) -> bool:
    return any(lease.kind == "git" and matches(lease.url_prefix, origin) for lease in leases)  # pyright: ignore[reportArgumentType]


async def _revoke_made(app: GitHubApp | None, made: list[InstallationToken] | None) -> None:
    for token in made or []:
        try:
            await app.revoke(token.token)  # pyright: ignore[reportOptionalMemberAccess]
        except GitHubUnavailable as exc:
            log.warning("a GitHub token made for a run that ended is left to expire", extra={"why": str(exc)})


async def _ask_github(
    state, app: GitHubApp | None, survey: Survey, curator: bool
) -> tuple[list[InstallationToken] | None, dict[str, str]]:
    if app is None:
        unset = ", ".join(state.config.curator_app_missing() if curator else state.config.github_app_missing())
        refusal = NO_CURATOR_APP if curator else NO_APP
        return None, {repo: refusal.format(missing=unset) for repo in survey.github}
    pusher = Pusher(survey.run.owner, survey.run.owner_github_id)
    kind = survey.run.kind
    tokens, reasons = await lease_autonomy.read_tokens(app, pusher, survey)
    writes = [where for repo, where in survey.github.items() if repo not in survey.read_only]
    if not writes:
        return tokens, reasons
    found = await app.tokens(
        writes,
        pusher,
        github_permissions(kind),
        workflows=github_workflows(kind),
        pull_requests=github_pull_requests(kind),
    )
    for repo, (owner, name) in survey.github.items():
        if f"{owner}/{name}" in found.missing and repo not in survey.read_only:
            reasons[repo] = found.missing[f"{owner}/{name}"]
    return [*found.tokens, *tokens], reasons


async def _lease_all(
    conn: AsyncConnection, run_id: int, survey: Survey, worker_id: int, sealer: Sealer, made, gateway, reasons, root
):
    leases = await _lease_secrets(conn, survey, worker_id, sealer)
    leases += await _lease_tokens(conn, survey, worker_id, sealer, made)
    leases += await gateway_leases.record(conn, gateway, survey.run, worker_id, sealer)
    await _note_uncovered(conn, run_id, survey, leases, reasons)
    hub, token_id = await run_access.lease(conn, survey.run, worker_id, sealer, root)
    return leases + hub, token_id


def _credentials(run_id: int, worker_id: int, survey: Survey, leases: list[Lease]) -> Credentials:
    missing = [
        MissingOrigin(repo=repo, origin=survey.origins[repo], reason=survey.missing[repo])
        for repo in survey.origins
        if repo in survey.missing
    ]
    extra = {
        "run_id": run_id,
        "worker_id": worker_id,
        "leases": len(leases),
        "secrets": sorted({lease.name for lease in leases if lease.provider == "secret" and lease.name[0] != "@"}),
        "github_tokens": sum(lease.provider == "github-app" for lease in leases),
        "missing": len(missing),
    }
    log.info("credentials leased", extra=extra)
    repos = [
        RunRepoSource(
            repo=repo,
            origin=survey.origins[repo],
            path=survey.places[repo].path if repo in survey.places else None,
            project=survey.places[repo].project if repo in survey.places else None,
        )
        for repo in survey.origins
    ]
    return Credentials(leases=[lease.to_json() for lease in leases], missing=missing, repos=repos)  # pyright: ignore[reportArgumentType]


async def _note_uncovered(
    conn: AsyncConnection, run_id: int, survey: Survey, leases: list[Lease], reasons: dict[str, str]
) -> None:
    for repo in survey.github:
        if not _covered(leases, survey.origins[repo]):  # pyright: ignore[reportArgumentType]
            survey.missing[repo] = reasons.get(repo) or (
                f"GitHub made no token for {'/'.join(survey.github[repo])}; ask again"
            )
    env_vars = {lease.env_var for lease in leases if lease.kind == "env"}
    missing = [survey.origins[repo] for repo in survey.missing]
    await note_refusals(conn, run_id, survey.refused, env_vars, missing)


def _names(values) -> str:
    return ",".join(sorted(set(values))) or "-"


def _ids(values) -> str:
    return ",".join(str(value) for value in sorted(set(values))) or "-"


def _lease_target(run: LeaseRun, leases: list[Lease], leased: dict[int, LeaseSecret]) -> str:
    secrets = [leased[lease.id] for lease in leases if lease.provider == "secret"]
    own = _ids(secret.id for secret in secrets if secret.agent is None and secret.pool is None)
    agents = ",".join(
        f"{secret.id}@{secret.agent or 'pool.' + str(secret.pool)}"
        for secret in sorted((s for s in secrets if s.agent is not None or s.pool is not None), key=lambda s: s.id)
    )
    accounts = _names(lease.name.partition(":")[2] for lease in leases if lease.provider == "github-app")
    named = f" agent-accounts={agents}" if agents else ""
    return f"{run.target} secrets={own} github-app={accounts} repos={_names(run.repos)}{named}{run.profile_text()}"


async def lease(app, user: Principal, run_id: int, root: str) -> Credentials:
    state = app.state
    sealer: Sealer | None = state.sealer
    engine = state.engine
    async with engine.begin() as conn:
        asking, survey = await survey_run(conn, user, run_id, lock=False, refreshable=True)
    ended = {secret.id: secret for secret in survey.secrets}
    rejected: set[int] = set()
    if sealer is not None:
        members = [secret for secret in survey.secrets if secret.agent is None and secret.owner_id is not None]
        rejected = await refresh_due(engine, sealer, members)
    curator = survey.run.curator is not None
    github: GitHubApp | None = getattr(state, "curator_app", None) if curator else state.github_app
    made: list[InstallationToken] | None = None
    reasons: dict[str, str] = {}
    checked, unchecked = await lease_autonomy.before_lease(engine, state, github, survey)
    if sealer is not None and survey.github and not survey.reusable():
        made, reasons = await _ask_github(state, github, survey, curator)
    token_id: int | None = None
    gateway = None if sealer is None else await gateway_leases.prepare(app, engine, survey.run, asking, root)
    try:
        async with engine.begin() as conn:
            worker_id, survey = await survey_run(conn, user, run_id, lock=True)
            lease_autonomy.narrow(survey, unchecked, checked)
            if sealer is None:
                missing_key = ", ".join(state.config.credentials_missing()) or "EVO_HUB_SECRETS_KEY"
                leases: list[Lease] = []
                survey.missing = {repo: NO_KEY.format(missing=missing_key) for repo in survey.origins}
            else:
                if rejected:
                    seen = {secret.id for secret in survey.secrets}
                    left = [ended[i] for i in sorted(rejected) if i in ended and i not in seen]
                    await fail_over_relogin(conn, survey.run, [*survey.secrets, *left], rejected)  # pyright: ignore[reportArgumentType]
                leases, token_id = await _lease_all(
                    conn, run_id, survey, worker_id, sealer, made, gateway, reasons, root
                )
            target = _lease_target(survey.run, leases, survey.leased) + (gateway.audit_text() if gateway else "")
            target += "" if token_id is None else f" run-access=token:{token_id}"
            await audit.record(
                conn,
                actor_id=user.user_id,
                token_id=user.token_id,
                action=audit.CREDENTIAL_LEASE,
                target=target,
                project_id=survey.run.project_id,
            )
            await lease_autonomy.audited(conn, survey, user.user_id, user.token_id)
    except Exception:  # the tokens made are recorded nowhere: revoke them rather than leave them out for an hour
        await _revoke_made(github, made)
        await gateway_leases.undo(app, gateway)
        raise
    return _credentials(run_id, worker_id, survey, leases)


async def give_back(app, user: Principal, run_id: int) -> GivenBack:
    state = app.state
    async with state.engine.begin() as conn:
        worker_id = (await worker_of(conn, user))[0]
        row = await repository.run_worker(conn, run_id)
        if row is None or row.worker_id != worker_id:
            raise NotFound(f"this worker never held run {run_id}")
        revoked = await end_leases(
            conn, run_id=run_id, worker_id=worker_id, actor_id=user.user_id, token_id=user.token_id, by="worker"
        )
    await revoke_tokens(state.engine, state.sealer, revoker(state), run_id=run_id)
    gateway_sync.poke(app)
    log.info("credentials given back", extra={"run_id": run_id, "worker_id": worker_id, "revoked": revoked})
    return GivenBack(revoked=revoked)
