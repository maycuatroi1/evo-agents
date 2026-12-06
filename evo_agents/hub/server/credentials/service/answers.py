"""The answer to a credential request: a pasted value becomes a secret, or the run runs as its owner or leases a found one."""

from __future__ import annotations

import logging

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.credentials import requests as credential_requests
from evo_agents.hub.credentials.core import HUB_TOKEN_ENV, HUB_URL_ENV, MAX_SECRET_BYTES, MAX_SECRETS_PER_OWNER
from evo_agents.hub.credentials.shares import credential_class, needs_terms_ack, terms_refusal
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.accounts.repository.oauth import drop_tokens
from evo_agents.hub.server.credentials.models.answers import KIND, Asked, Kept
from evo_agents.hub.server.credentials.models.sealing import Sealer, secret_aad
from evo_agents.hub.server.credentials.models.secrets import NO_KEY
from evo_agents.hub.server.credentials.repository import answers as repository
from evo_agents.hub.server.credentials.repository.secrets import bind_secret, live_secrets, lock_owner, upsert
from evo_agents.hub.server.credentials.service import resolver
from evo_agents.hub.server.credentials.service.secrets import audit_target
from evo_agents.hub.server.decisions.models import AnswerIn
from evo_agents.hub.server.runs.service.admin_acts import OnBehalf
from evo_agents.hub.server.security import Principal

log = logging.getLogger(__name__)


def checked(decision_id: int, request: dict | None, body: AnswerIn) -> Asked:
    value = None if body.secret is None else body.secret.get_secret_value()
    option = body.option
    env_var = None if request is None else request.get("env_var")
    if value is None:
        if request is not None and credential_requests.gives_value(option):
            raise HTTPException(
                422,
                f"option {option} of decision {decision_id} gives the value of {env_var}: paste it with "
                f"`evo-agents hub decision answer {decision_id} --secret`, or in the password field on the web",
            )
        return Asked(option, None)
    if env_var is None:
        raise HTTPException(422, f"decision {decision_id} asks for no variable's value: answer it without one")
    option = option or credential_requests.VALUE
    if not credential_requests.gives_value(option):
        raise HTTPException(
            422,
            f"option {option} of decision {decision_id} takes no value: send the value with option "
            f"{credential_requests.VALUE} or {credential_requests.BOTH}, or answer without it",
        )
    if len(value.encode()) > MAX_SECRET_BYTES:
        raise HTTPException(422, f"a secret's value is at most {MAX_SECRET_BYTES} bytes of UTF-8")
    if "\x00" in value:
        raise HTTPException(422, "a secret's value may not hold a NUL character")
    if body.text is not None and value in body.text:
        raise HTTPException(
            422, "your words hold the value you pasted, and they go to the agent: answer again without it in them"
        )
    return Asked(option, value)


def acts(request: dict | None, asked: Asked) -> bool:
    return request is not None and (
        asked.value is not None
        or credential_requests.grants_account(asked.option)
        or credential_requests.binds_found(asked.option)
    )


def with_sentence(words: str | None, sentence: str) -> str:
    text = sentence if words is None else f"{words.strip()}\n\n{sentence}"
    if len(text.encode()) > runs.MAX_ANSWER_BYTES:
        room = runs.MAX_ANSWER_BYTES - len(sentence.encode()) - 2
        raise HTTPException(
            422, f"your words and what the hub adds to them pass {runs.MAX_ANSWER_BYTES} bytes: keep them to {room}"
        )
    return text


async def _owner(conn: AsyncConnection, user: Principal, run_id: int, decision_id: int) -> None:
    owner_id, login = await repository.run_owner(conn, run_id)
    if owner_id != user.user_id:
        raise HTTPException(
            403,
            f"only {login}, who dispatched run {run_id}, gives it a credential or their account: answer decision "
            f"{decision_id} with option {credential_requests.REFUSE}, or with words alone",
        )


async def _own_worker(conn: AsyncConnection, user: Principal, run_id: int) -> int | None:
    return await repository.own_worker(conn, user.user_id, run_id)


async def keep_value(
    conn: AsyncConnection,
    sealer: Sealer,
    user: Principal,
    project_id: int,
    run_id: int,
    decision_id: int,
    request: dict,
    value: str,
) -> Kept:
    env_var = request["env_var"]
    proposed = request.get("secret_name") or credential_requests.default_secret_name(env_var)
    await lock_owner(conn, user.user_id)
    found = await repository.same_secret(conn, user.user_id, project_id, env_var, proposed)
    bind = False
    if found is not None:
        name, environment = found.name, found.environment
    else:
        held = await _named(conn, user, proposed, env_var, decision_id)
        name, environment, bind = proposed, None if held is None else held.environment, True
    secret_id, created = await _write_value(conn, sealer, user, name, env_var, environment, value, decision_id)
    if bind:
        worker_id = await _own_worker(conn, user, run_id)
        if created:
            await bind_secret(conn, secret_id, [project_id], [worker_id] if worker_id is not None else [])
        else:
            await repository.add_binding(conn, secret_id, project_id, worker_id)
    return Kept(name, created)


async def _named(conn: AsyncConnection, user: Principal, name: str, env_var: str, decision_id: int):
    held = await repository.named_secret(conn, user.user_id, name)
    if held is not None and (held.kind != KIND or held.env_var != env_var):
        raise HTTPException(
            409,
            f"your secret {name} is for something else than {env_var}: rename or delete it, or keep the value "
            f"with `evo-agents hub secret set` under another name, then answer decision {decision_id} without it",
        )
    if held is None and await live_secrets(conn, user.user_id, name) >= MAX_SECRETS_PER_OWNER:
        raise HTTPException(409, f"you keep {MAX_SECRETS_PER_OWNER} secrets already: delete one before adding another")
    return held


async def _write_value(
    conn: AsyncConnection,
    sealer: Sealer,
    user: Principal,
    name: str,
    env_var: str,
    environment,
    value: str,
    decision_id: int,
) -> tuple[int, bool]:
    sealed = sealer.seal(value, secret_aad(user.user_id, name, KIND))
    secret_id, created = await upsert(
        conn,
        user.user_id,
        name,
        kind=KIND,
        env_var=env_var,
        url_prefix=None,
        username=None,
        environment=environment,
        sealed=sealed.ciphertext,
        nonce=sealed.nonce,
        key_id=sealed.key_id,
        expires_at=None,
    )
    await drop_tokens(conn, secret_id)
    target = f"{audit_target(secret_id)} decision:{decision_id}"
    await audit.record(conn, actor_id=user.user_id, token_id=user.token_id, action=audit.SECRET_PUT, target=target)
    extra = {"secret": name, "kind": KIND, "login": user.login, "replaced": not created, "decision_id": decision_id}
    log.info("secret written from a decision", extra=extra | {"key_id": sealed.key_id})
    return secret_id, created


async def give(
    conn: AsyncConnection,
    user: Principal,
    sealer: Sealer | None,
    access,
    project: str,
    decision_id: int,
    run_id: int,
    request: dict,
    asked: Asked,
    *,
    behalf: OnBehalf | None = None,
) -> str:
    if behalf is not None:
        return await give_for_run(conn, user, sealer, access, decision_id, run_id, request, asked, behalf)
    await _owner(conn, user, run_id, decision_id)
    said = []
    if asked.value is not None:
        if sealer is None:
            raise HTTPException(503, NO_KEY.format(missing="EVO_HUB_SECRETS_KEY"))
        kept = await keep_value(conn, sealer, user, access.project_id, run_id, decision_id, request, asked.value)
        how = "a new secret" if kept.created else "the value it held replaced"
        said.append(
            f"{user.login} gave {request['env_var']}: the hub keeps it as their secret {kept.name} of kind env for "
            f"project {project} ({how}), and leases it to the run."
        )
    if credential_requests.binds_found(asked.option) and request.get("env_var") is not None:
        name = await resolver.bind_chosen(conn, user, access.project_id, run_id, decision_id, request)
        said.append(
            f"{user.login} leases the run their secret {name} of kind env, which sets {request['env_var']}: the hub "
            f"binds it to project {project} on the run's worker, its other bindings kept."
        )
    if credential_requests.grants_account(asked.option):
        from evo_agents.hub.server.runs.service.controls import let_run_as_owner

        if await let_run_as_owner(conn, user, access, project, run_id, f"by=decision:{decision_id}"):
            said.append(
                f"{user.login} lets the run run as them on the hub, secrets, tokens and workers aside: "
                f"{HUB_TOKEN_ENV} and {HUB_URL_ENV} come with its leases."
            )
        else:
            said.append(f"The run runs as {user.login} on the hub already.")
    said.append(
        f"The worker takes the run's leases again: read them with `{credential_requests.ENV_COMMAND}` before the "
        "command that needs them (a run that resumes has them in its environment from its start)."
    )
    return " ".join(said)


async def give_for_run(
    conn: AsyncConnection,
    user: Principal,
    sealer: Sealer | None,
    access,
    decision_id: int,
    run_id: int,
    request: dict,
    asked: Asked,
    behalf: OnBehalf,
) -> str:
    env_var = request.get("env_var")
    if credential_requests.grants_account(asked.option) or credential_requests.binds_found(asked.option):
        raise HTTPException(
            403,
            f"{user.login} answers decision {decision_id} as {behalf.as_what}: only {behalf.owner}, who dispatched "
            f"run {run_id}, lends it their own secret or account; give the value of {env_var} with option "
            f"{credential_requests.VALUE} and --secret, which stays your secret for that run alone, or answer with "
            f"option {credential_requests.REFUSE}",
        )
    if asked.value is None or env_var is None:
        raise HTTPException(422, f"decision {decision_id} takes from an admin the value of {env_var} alone")
    if needs_terms_ack(credential_class(KIND, env_var)):
        raise HTTPException(409, f"{env_var} is the login of a personal subscription: {terms_refusal()}")
    if sealer is None:
        raise HTTPException(503, NO_KEY.format(missing="EVO_HUB_SECRETS_KEY"))
    name = request.get("secret_name") or credential_requests.default_secret_name(env_var)
    await lock_owner(conn, user.user_id)
    await _refuse_held(conn, user, access, name, decision_id, run_id)
    await _named(conn, user, name, env_var, decision_id)
    secret_id, _ = await _write_value(conn, sealer, user, name, env_var, None, asked.value, decision_id)
    share_id = await _lend_for_run(conn, user, access, run_id, secret_id)
    return (
        f"{user.login}, {behalf.as_what}, gave {env_var}: the hub keeps it as their own new secret {name} of kind env "
        f"and lends it to this run alone under share {share_id}, never as {behalf.owner}'s. The worker takes "
        f"the run's leases again: read them with `{credential_requests.ENV_COMMAND}` before the command that needs "
        "them (a run that resumes has them in its environment from its start)."
    )


async def _refuse_held(
    conn: AsyncConnection, user: Principal, access, name: str, decision_id: int, run_id: int
) -> None:
    if not await repository.holds_secret(conn, user.user_id, name):
        return
    project = access.name
    raise HTTPException(
        409,
        f"you keep a secret named {name} already: answering decision {decision_id} with a value would replace it, "
        "and its value, which the runs that lease it use, would be lost; nothing was written. Cancel run "
        f"{run_id} with `evo-agents hub run cancel {run_id} --project {project}` and dispatch it again as yourself, "
        f"whose runs get your secret {name}, or answer with `evo-agents hub decision answer {decision_id} --option "
        f"{credential_requests.REFUSE} --project {project}`",
    )


async def _lend_for_run(conn: AsyncConnection, user: Principal, access, run_id: int, secret_id: int) -> int:
    grantee_id, grantee = await repository.run_principal(conn, run_id)
    found = await repository.live_run_share(conn, secret_id, run_id)
    if found is not None:
        return found
    share_id = await repository.insert_run_share(
        conn, secret_id, grantee_id, run_id, access.project_id, created_by=user.user_id
    )
    target = (
        f"share:{share_id} {audit_target(secret_id)} credential=env grantee=user:{grantee} projects={access.name} "
        f"run={run_id}"
    )
    await audit.record(conn, actor_id=user.user_id, token_id=user.token_id, action=audit.SHARE_CREATE, target=target)
    return share_id
