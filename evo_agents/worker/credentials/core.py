"""The leases of a run on this worker: kept in the daemon's memory, handed to git and the agent, and given back
(docs/credentials.md, "How the daemon hands leases over").
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
import time
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeVar
from urllib.parse import urlsplit

from evo_agents.hub.credentials.core import (
    DEFAULT_GIT_USERNAME,
    Lease,
    env_name_refusal,
    normalize_origin,
)
from evo_agents.worker.credentials.handover import (  # noqa: F401 (callers read them as credentials.<name>, as before)
    SOCKET_TIMEOUT_SECONDS,
    ask,
    bind_socket,
    config_env,
    covering,
    credential_asks,
    env_command,
    forget,
    git_config,
    held_values,
    helper_command,
    https_url,
    peer_uid,
    redact,
    remember,
    run_access_env,
    run_values,
    scrub,
    socket_path,
)
from evo_agents.worker.home import HOME_VARIABLE, WorkerHome
from evo_agents.worker.runtimes import gateway

log = logging.getLogger("evo_agents.worker")

DIR_MODE = 0o700
MAX_REQUEST_BYTES = 16 * 1024
TAKE_TRIES = 9
RELEASE_TRIES = 5
REFRESH_TIMEOUT_SECONDS = 30.0
TICKET_VARIABLE = "EVO_GIT_TICKET"
ENV_TICKET_VARIABLE = "EVO_ENV_TICKET"
PANE_TICKET_SECONDS = 120.0
PUSH_TIMEOUT_SECONDS = 900.0
OPEN_TIMEOUT_SECONDS = 600.0
# A guarded run's agent gets no credential helper for any URL, so neither the lease nor the machine's helpers answer.
GUARDED_AGENT_CONFIG = (("credential.helper", ""),)
# Config the agent wrote into the checkout (hooks, fsmonitor, a remote or receivepack) must not run under the lease.
DAEMON_GIT_CONFIG = (
    ("core.hooksPath", os.devnull),
    ("core.fsmonitor", "false"),
    ("protocol.allow", "never"),
    ("protocol.https.allow", "always"),
)
MISSING_NOTE = "no leased credential for {origin}: {reason}; git uses this machine's own"
NOT_COVERED = "no lease of the run covers the origin of this worker's checkout"
GIT_ACTIONS = ("get", "store", "erase")

T = TypeVar("T")


def _now() -> datetime:
    return datetime.now(UTC)


class RunCredentials:
    def __init__(
        self,
        run_id: int,
        home: WorkerHome,
        base_env: Mapping[str, str],
        note: Callable[..., None],
        *,
        guarded: bool = False,
    ):
        self.run_id = int(run_id)
        # A Curator or release run: no push credential reaches its agent (docs/credentials.md, "Guarded runs").
        self.guarded = guarded
        self.pusher: Callable[[str, str | None], Awaitable[dict]] | None = None
        self.opener: Callable[[str], Awaitable[dict]] | None = None
        self._tickets: set[str] = set()
        self._pane_tickets: dict[str, float] = {}
        self.home = home
        self.path = socket_path(home, run_id)
        self.base_env = base_env
        self.note = note
        self.hub = None
        self.leases: list[Lease] = []
        self.missing: list[dict] = []
        self.agent_vars: dict[str, str] = {}
        self.git_vars: dict[str, str] = {}
        self.origins: dict[str, list[str]] = {}
        self.sources: dict[str, dict] = {}
        self.asked = False
        self._server: asyncio.AbstractServer | None = None
        self._lock = asyncio.Lock()

    def __repr__(self) -> str:  # the values stay out of tracebacks
        return f"RunCredentials(run={self.run_id}, leases={len(self.leases)})"

    @property
    def withheld(self) -> frozenset[str]:
        return frozenset(self.agent_vars)

    def pane_command(self) -> str | None:
        if not self.agent_vars:
            return None
        command = env_command(self.run_id)
        if not self.guarded:
            return command
        now = time.monotonic()
        self._pane_tickets = {ticket: ends for ticket, ends in self._pane_tickets.items() if ends > now}
        ticket = secrets.token_urlsafe(32)
        self._pane_tickets[ticket] = now + PANE_TICKET_SECONDS
        return f"{ENV_TICKET_VARIABLE}={ticket} {command}"

    async def take(self, hub, origins: Mapping[str, Sequence[str]], *, stop: asyncio.Event | None = None) -> None:
        from evo_agents.worker.hubapi import Refused, Unreachable, hub_retry

        self.hub = hub
        self.origins = {repo: list(urls) for repo, urls in origins.items()}
        if self.pusher is not None:
            await self._open_for_agent("its agent cannot have a step pushed")
        elif self.opener is not None:
            await self._open_for_agent("its agent cannot open a repo")

        def ask_hub():
            self.asked = True
            return hub.credentials(self.run_id)

        def retrying(exc: BaseException, delay: float) -> None:
            log.warning(
                "credentials not taken; asking again",
                extra={"run_id": self.run_id, "retry_in_s": round(delay, 1), "error": str(exc)},
            )

        policy = replace(
            hub_retry(TAKE_TRIES),
            retry_on=lambda exc: isinstance(exc, Unreachable) and not (stop is not None and stop.is_set()),
        )
        try:
            answer = await policy.acall(ask_hub, sleep=lambda seconds: _wait_or(stop, seconds), retrying=retrying)
        except Unreachable as exc:
            self.note(f"The hub did not answer for the run's credentials ({exc}): git uses this machine's own.")
            return
        except Refused as exc:  # nothing was leased; an older hub without the route answers 404
            self.asked = False
            self.note(f"The hub leased this run no credentials ({exc}): git uses this machine's own.")
            return
        self._keep(answer)
        await self._serve_leases()
        self._note_missing(origins)
        log.info(
            "credentials taken",
            extra={
                "run_id": self.run_id,
                "leases": len(self.leases),
                "names": sorted(lease.name for lease in self.leases),
                "missing": len(self.missing),
            },
        )

    def _keep(self, answer) -> None:
        leases = []
        items = answer.get("leases") if isinstance(answer, dict) else None
        for item in items if isinstance(items, list) else []:
            try:
                lease = Lease.from_json(item)
            except (KeyError, TypeError, ValueError):
                log.warning("a lease the hub sent was not read", extra={"run_id": self.run_id})
                continue
            remember(lease.value, self.run_id)
            leases.append(lease)
        self.leases = leases
        missing = answer.get("missing") if isinstance(answer, dict) else None
        self.missing = [item for item in missing or [] if isinstance(item, dict)]
        repos = answer.get("repos") if isinstance(answer, dict) else None
        for item in repos if isinstance(repos, list) else []:
            if isinstance(item, dict) and isinstance(item.get("repo"), str) and item["repo"]:
                self.sources[item["repo"]] = {key: item.get(key) for key in ("origin", "path", "project")}

    @property
    def gateway(self) -> Lease | None:
        return gateway.lease_of(self.leases)

    @property
    def unleased(self) -> dict[str, str]:
        found: dict[str, str] = {}
        for item in self.missing:
            repo = str(item.get("repo") or "")
            if repo:
                found.setdefault(repo, str(item.get("reason") or "the hub gave no reason"))
        return found

    @property
    def unlisted(self) -> dict[str, str]:
        found: dict[str, str] = {}
        for item in self.missing:
            repo = str(item.get("repo") or "")
            if repo and not item.get("origin"):
                found.setdefault(repo, str(item.get("reason") or "the project lists no origin for it"))
        return found

    async def _serve_leases(self) -> None:
        self._hand_over(self.origins)
        if not self.leases or self._server is not None:
            return
        try:
            await self._open()
        except OSError as exc:
            log.error("the run's credential socket did not open", extra={"run_id": self.run_id, "error": str(exc)})
            self.note(
                f"The run's credential socket did not open ({type(exc).__name__}: {exc}): git uses this machine's "
                "own credentials."
            )
            self.agent_vars = {
                k: v for k, v in self.agent_vars.items() if not k.startswith("GIT_CONFIG_") or self.guarded
            }
            self.git_vars = {}

    def _hand_over(self, origins: Mapping[str, Sequence[str]]) -> None:
        env: dict[str, str] = {}
        route = self.gateway
        for lease in self.leases:
            if not lease.is_env or not lease.env_var:
                continue
            refusal = env_name_refusal(lease.env_var)
            if refusal is None and gateway.drops(route, lease.env_var):
                refusal = "the run's model goes through the hub's gateway route, which Claude Code reaches by its token"
            if refusal is not None:
                self.note(f"The lease {lease.name} is not put into the agent's environment: {refusal}.")
                continue
            if lease.env_var not in env:
                env[lease.env_var] = lease.value
        access, refusal = run_access_env(self.leases, getattr(self.hub, "url", None), guarded=self.guarded)
        if refusal is not None:
            self.note(f"The run's token of the hub is not put into the agent's environment: {refusal}.")
        env.update(access)
        if route is not None:
            env.update(gateway.agent_env(route, self.base_env))
        unleased = self.unleased
        urls = [url for repo, found in origins.items() if repo not in unleased for url in found]
        entries = git_config(urls, self.leases, helper_command(self.run_id))
        config = config_env(self.base_env, entries)
        if self.guarded:
            self.agent_vars = {**env, **config_env(self.base_env, GUARDED_AGENT_CONFIG)}
            daemon = config_env(self.base_env, [*entries, *DAEMON_GIT_CONFIG]) if entries else {}
            self.git_vars = {**daemon, HOME_VARIABLE: str(self.home.root)} if entries else {}
            return
        self.agent_vars = {**env, **config}
        self.git_vars = {**config, HOME_VARIABLE: str(self.home.root)} if config else {}

    @contextlib.contextmanager
    def ticketed(self, base: Mapping[str, str]):
        env = {**base, **self.git_vars}
        if not self.guarded or not self.git_vars:
            yield env
            return
        ticket = secrets.token_urlsafe(32)
        self._tickets.add(ticket)
        try:
            yield {**env, TICKET_VARIABLE: ticket}
        finally:
            self._tickets.discard(ticket)

    def _note_missing(self, origins: Mapping[str, Sequence[str]], only: Collection[str] | None = None) -> None:
        said: set[str] = set()
        for item in self.missing:
            repo = str(item.get("repo") or "")
            if only is not None and repo not in only:
                continue
            local = list(origins.get(repo) or ())
            origin = item.get("origin") or (local[0] if local else repo)
            said.add(repo)
            reason = str(item.get("reason") or "the hub gave no reason")
            self.note(MISSING_NOTE.format(origin=origin, reason=reason), repo=repo, origin=item.get("origin"))
        for repo, urls in origins.items():
            for url in urls if only is None or repo in only else ():
                if repo not in said and covering(self.leases, url) is None:
                    said.add(repo)
                    self.note(MISSING_NOTE.format(origin=url, reason=NOT_COVERED), repo=repo, origin=url)

    async def _open_for_agent(self, without: str) -> None:
        if self._server is not None:
            return
        try:
            await self._open()
        except OSError as exc:
            log.error("the run's socket did not open", extra={"run_id": self.run_id, "error": str(exc)})
            self.note(f"The run's socket did not open ({type(exc).__name__}: {exc}): {without}.")

    async def _open(self) -> None:
        self.path.parent.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        os.chmod(self.path.parent, DIR_MODE)
        sock = bind_socket(self.path)
        try:
            self._server = await asyncio.start_unix_server(self._serve, sock=sock, limit=MAX_REQUEST_BYTES)
        except BaseException:
            sock.close()
            raise

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            uid = peer_uid(writer.get_extra_info("socket"))
            if uid != os.getuid():
                log.warning(
                    "the run's credential socket refused a process of another user",
                    extra={"run_id": self.run_id, "uid": uid},
                )
                return
            line = await asyncio.wait_for(reader.readline(), SOCKET_TIMEOUT_SECONDS)
            request = json.loads(line or b"null")
            answer = await self.answer(request if isinstance(request, dict) else {})
            writer.write(json.dumps(answer, ensure_ascii=False, separators=(",", ":")).encode() + b"\n")
            await asyncio.wait_for(writer.drain(), SOCKET_TIMEOUT_SECONDS)
        except (TimeoutError, ValueError, OSError) as exc:
            log.warning(
                "a request to the run's credential socket failed",
                extra={"run_id": self.run_id, "error": type(exc).__name__},
            )
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def answer(self, request: dict) -> dict:
        op = request.get("op")
        if op == "git":
            if self.guarded and not self._ticket_ok(request.get("ticket")):
                log.warning(
                    "the credential socket of a run of the Curator refused an ask without a ticket",
                    extra={"run_id": self.run_id},
                )
                return {}
            lease = await self.git_lease(request)
            if lease is None:
                return {}
            return {"username": lease.username or DEFAULT_GIT_USERNAME, "password": lease.value}
        if op == "env":
            if self.guarded and not self._pane_ticket_ok(request.get("ticket")):
                log.warning(
                    "the credential socket of a run of the Curator refused op env without a ticket of its pane",
                    extra={"run_id": self.run_id},
                )
                return {}
            return {"env": dict(self.agent_vars)}
        if op == "push":
            return await self._push(request)
        if op == "open":
            return await self._open_repo(request)
        if op == "leaks":
            from evo_agents.worker import lease_leaks

            path, source, remote = (str(request.get(key) or "") for key in ("path", "source", "remote"))
            mine = run_values(self.run_id)
            return {"commit": await lease_leaks.leaked_commit(Path(path), source, remote, mine) if path else None}
        return {"error": "the socket answers op git, op env, op push, op open and op leaks"}

    def _ticket_ok(self, ticket) -> bool:
        return isinstance(ticket, str) and any(secrets.compare_digest(ticket, held) for held in self._tickets)

    def _pane_ticket_ok(self, ticket) -> bool:
        if not isinstance(ticket, str):
            return False
        now = time.monotonic()
        held = next((item for item in self._pane_tickets if secrets.compare_digest(ticket, item)), None)
        if held is None:
            return False
        ends = self._pane_tickets.pop(held)
        return ends > now

    async def _push(self, request: dict) -> dict:
        repo, title = request.get("repo"), request.get("title")
        if self.pusher is None:
            return {
                "error": "this run pushes nothing for its agent: only a Builder of the Curator asks the daemon to push"
            }
        if not isinstance(repo, str) or not repo:
            return {"error": "name the repo to push"}
        try:
            return await asyncio.wait_for(
                self.pusher(repo, title if isinstance(title, str) else None), PUSH_TIMEOUT_SECONDS
            )
        except TimeoutError:
            return {"error": f"the push of {repo} took more than {PUSH_TIMEOUT_SECONDS:g}s"}

    async def _open_repo(self, request: dict) -> dict:
        repo = request.get("repo")
        if self.opener is None:
            return {"error": "this run opens no repo for its agent: only a chat run's agent opens the repos it needs"}
        if not isinstance(repo, str) or not repo.strip():
            return {"error": "name the repo to open"}
        try:
            return await asyncio.wait_for(self.opener(repo.strip()), OPEN_TIMEOUT_SECONDS)
        except TimeoutError:
            return {"error": f"opening {repo.strip()} took more than {OPEN_TIMEOUT_SECONDS:g}s"}
        except Exception as exc:  # the agent gets why, rather than a socket that never answers
            log.exception("a repo was not opened for the run's agent", extra={"run_id": self.run_id, "repo": repo})
            return {"error": f"opening {repo.strip()} failed: {type(exc).__name__}: {exc}"}

    async def git_lease(self, request: Mapping) -> Lease | None:
        protocol, host = str(request.get("protocol") or ""), str(request.get("host") or "")
        path = str(request.get("path") or "")
        if protocol != "https" or not host:  # a lease never goes over plain http, whatever the hub's prefix covers
            return None
        lease = self._choose(protocol, host, path)
        if lease is not None and lease.needs_refresh(_now()):
            await self.refresh()
            lease = self._choose(protocol, host, path)
        return lease

    def _choose(self, protocol: str, host: str, path: str) -> Lease | None:
        lease = covering(self.leases, f"{protocol}://{host}/{path.lstrip('/')}")
        if lease is not None or path:
            return lease
        # Without the path (a git that did not send it) only a lease alone on the host can be meant.
        same = [item for item in self.leases if item.is_git and _host_of(item.url_prefix) == host.lower()]
        return same[0] if len(same) == 1 else None

    async def refresh(self) -> None:
        async with self._lock:
            if self.hub is None or not any(lease.needs_refresh(_now()) for lease in self.leases):
                return
            try:
                answer = await asyncio.wait_for(self.hub.credentials(self.run_id), REFRESH_TIMEOUT_SECONDS)
            except Exception as exc:  # HubProblem or a timeout: git gets the token it has
                log.warning(
                    "a GitHub token near its end was not asked for again",
                    extra={"run_id": self.run_id, "error": f"{type(exc).__name__}: {exc}"},
                )
                return
            self._keep(answer)
            log.info("credentials asked for again", extra={"run_id": self.run_id, "leases": len(self.leases)})

    def covers(self, repo: str) -> bool:
        if repo in self.unleased:
            return False
        return any(covering(self.leases, url) is not None for url in self.origins.get(repo) or ())

    async def renew(self) -> bool:
        from evo_agents.worker.hubapi import HubProblem

        async with self._lock:
            if self.hub is None:
                return False
            try:
                await self.hub.release_credentials(self.run_id)
                answer = await self.hub.credentials(self.run_id)
            except HubProblem as exc:
                log.warning("the run's leases were not taken again", extra={"run_id": self.run_id, "error": str(exc)})
                return False
            self._keep(answer)
            await self._serve_leases()
            log.info("credentials taken again", extra={"run_id": self.run_id, "leases": len(self.leases)})
            return True

    async def swap(self) -> bool:
        from evo_agents.worker.hubapi import HubProblem

        async with self._lock:
            if self.hub is None:
                return False
            try:
                answer = await self.hub.credentials(self.run_id)
            except HubProblem as exc:
                log.warning("the run's leases were not taken again", extra={"run_id": self.run_id, "error": str(exc)})
                return False
            self._keep(answer)
            await self._serve_leases()
            log.info("credentials swapped", extra={"run_id": self.run_id, "leases": len(self.leases)})
            return True

    def reach(self, repo: str, urls: Sequence[str]) -> None:
        self.origins[repo] = list(urls)
        self._hand_over(self.origins)

    async def add(self, repo: str, urls: Sequence[str]) -> None:
        from evo_agents.worker.hubapi import HubProblem, Refused

        async with self._lock:
            self.origins[repo] = list(urls)
            if self.hub is None:
                return
            asked, self.asked = self.asked, True
            try:
                answer = await self.hub.credentials(self.run_id)
            except HubProblem as exc:
                if isinstance(exc, Refused):
                    self.asked = asked
                reason = f"the hub did not lease the run its credentials again ({exc})"
                origin = urls[0] if urls else repo
                self.missing.append({"repo": repo, "origin": origin, "reason": reason})
                self.note(MISSING_NOTE.format(origin=origin, reason=reason), repo=repo, origin=origin)
                return
            self._keep(answer)
            await self._serve_leases()
            log.info("credentials taken for a repo opened", extra={"run_id": self.run_id, "repo": repo})
        self._note_missing({repo: list(urls)}, only=(repo,))

    async def with_renewal(self, repo: str, push: Callable[[], Awaitable[T]]) -> T:
        from evo_agents.worker.gitops import GitAuthError

        try:
            return await push()
        except GitAuthError as exc:
            leased = self.covers(repo)
            reason = self.unleased.get(repo)
            if not leased and reason is None:
                raise
            if leased:
                self.note(
                    f"The push of {repo} failed to authenticate ({exc}): the run gives its leases back, takes them "
                    "again and pushes once more.",
                    repo=repo,
                )
            else:
                self.note(
                    f"The push of {repo} failed to authenticate with this machine's credentials ({exc}), and the hub "
                    f"leased none for it ({reason}): the run asks the hub again and pushes once more if a lease "
                    "covers it now.",
                    repo=repo,
                )
            renewed = await self.renew()
            if not leased and not (renewed and self.covers(repo)):
                reason = self.unleased.get(repo, reason)
                raise GitAuthError(f"{exc}; the hub leased no credential for {repo}: {reason}") from None
            if not renewed:
                raise
        return await push()

    async def close(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(server.wait_closed(), SOCKET_TIMEOUT_SECONDS)
        with contextlib.suppress(OSError):
            self.path.unlink(missing_ok=True)

    async def release(self, *, stop: asyncio.Event | None = None, tries: int = RELEASE_TRIES) -> None:
        await self.close()
        self.leases, self.agent_vars, self.git_vars = [], {}, {}
        self._pane_tickets.clear()
        forget(self.run_id)
        if not self.asked or self.hub is None:
            return
        self.asked = False
        from evo_agents.worker.hubapi import HubProblem, Unreachable, hub_retry

        tried = 0

        def give_back():
            nonlocal tried
            tried += 1
            return self.hub.release_credentials(self.run_id)  # pyright: ignore[reportOptionalMemberAccess]

        policy = replace(
            hub_retry(max(1, tries)),
            retry_on=lambda exc: (
                isinstance(exc, Unreachable) and not (stop is not None and stop.is_set() and tried >= 2)
            ),
        )
        try:
            answer = await policy.acall(give_back, sleep=lambda seconds: _wait_or(stop, seconds))
        except Unreachable as exc:
            log.warning(
                "leases not given back: the hub takes them back itself once the run ended",
                extra={"run_id": self.run_id, "error": str(exc)},
            )
            return
        except HubProblem as exc:
            log.warning("leases not given back", extra={"run_id": self.run_id, "error": str(exc)})
            return
        log.info("leases given back", extra={"run_id": self.run_id, "revoked": answer.get("revoked")})


def _host_of(url: str | None) -> str | None:
    parts = urlsplit(normalize_origin(url or ""))
    if not parts.hostname:
        return None
    return f"{parts.hostname}:{parts.port}" if parts.port else parts.hostname


async def _wait_or(event: asyncio.Event | None, seconds: float) -> None:
    if event is None:
        await asyncio.sleep(max(0.0, seconds))
        return
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(event.wait(), max(0.0, seconds))
