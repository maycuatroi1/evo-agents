"""The repos of a run this worker has no checkout of, cloned through the run's leases before the run goes on."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from evo_agents.worker import checkouts, gitops
from evo_agents.worker.runner import parallel
from evo_agents.worker.runner.common import RunFailed, fetch_cause

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run


async def ensure(run: Run, repos: Iterable, *, best_effort: bool = False) -> None:
    names = list(dict.fromkeys(name for name in repos if isinstance(name, str) and name))
    missing = [name for name in names if run.daemon.checkout_for(run.project, name) is None]
    late = [name for name in names if name not in missing and not run.credentials.origins.get(name)]
    if late:
        await parallel.each(run, late, lambda name: _reach(run, name, run.daemon.checkout_for(run.project, name)))
    if not missing:
        return
    run.note(f"No checkout of {', '.join(missing)} on this worker: setting each one up before the run goes on.")

    async def one(name: str) -> None:
        try:
            await _one(run, name)
        except RunFailed as exc:
            if not best_effort:
                raise
            run.note(f"No checkout of {name} could be set up: {exc.error}. The run goes on without it.", repo=name)

    await parallel.each(run, missing, one)


def _source(run: Run, name: str) -> dict:
    found = dict(run.credentials.sources.get(name) or {})
    for entry in (run.daemon.config.repos.get(run.project) or {}).get("repos") or []:
        if isinstance(entry, dict) and entry.get("name") == name:
            found["path"] = found.get("path") or entry.get("path")
            found["origin"] = found.get("origin") or entry.get("origin")
    return found


async def _one(run: Run, name: str) -> None:
    daemon = run.daemon
    source = _source(run, name)
    path = source.get("path") if isinstance(source.get("path"), str) else None
    target = await asyncio.to_thread(checkouts.clone_place, daemon.config, run.project, name, path, daemon.home.root)
    async with daemon.repo_lock(target):
        existing = daemon.checkout_for(run.project, name)
        if existing is not None:
            run.note(f"Another run set up the checkout of {name} at {existing} meanwhile: the run uses it.", repo=name)
            await _reach(run, name, existing)
            return
        if checkouts.is_work_tree(target):
            run.note(f"Found a checkout of {name} at {target}: the run uses it.", repo=name)
            await _adopt(run, name, target)
            return
        origin = source.get("origin") if isinstance(source.get("origin"), str) else None
        if not origin:
            raise RunFailed(
                f"this worker has no checkout of {run.project}/{name}, and neither project {run.project} nor another "
                "project of the run's owner lists an origin to clone it from: add the repo with its origin to the "
                "harness and run `evo-agents hub project register` again",
                cause="origin",
            )
        if target.exists() and (not target.is_dir() or any(target.iterdir())):
            elsewhere = daemon.home.root / "checkouts" / run.project / name
            run.note(f"{target} is taken by something that is no checkout of {name}: cloning into {elsewhere}.")
            target = elsewhere
            if checkouts.is_work_tree(target):
                await _adopt(run, name, target)
                return
        elif target.exists():
            target.rmdir()
        run.note(f"Cloning {name} from {origin} into {target}.", repo=name, origin=origin)
        run.credentials.reach(name, [origin])
        try:
            with run.credentials.ticketed(daemon.env) as env:
                await gitops.clone(origin, target, env=env)
        except gitops.GitError as exc:
            cause = fetch_cause(exc)
            raise RunFailed(f"cloning {name} from {origin} into {target} failed: {exc}", cause=cause) from None
        except OSError as exc:
            raise RunFailed(f"cloning {name} into {target} failed: {exc}", cause="checkout") from None
        daemon.add_checkout(run.project, name, target)
        run.note(f"Cloned {name} into {target}: the worker keeps it as its checkout.", repo=name)


async def _adopt(run: Run, name: str, path: Path) -> None:
    await _reach(run, name, path)
    run.daemon.add_checkout(run.project, name, path)


async def _reach(run: Run, name: str, path: Path | None) -> None:
    if path is None:
        return
    urls: list[str] = []
    with contextlib.suppress(gitops.GitError, OSError):
        urls = await gitops.remote_urls(path)
    if urls:
        run.credentials.reach(name, urls)
