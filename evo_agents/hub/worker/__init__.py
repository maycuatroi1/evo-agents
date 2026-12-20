"""``evo-agents hub worker``: the process that runs the hub's background jobs from the procrastinate queue in Postgres.
The jobs and their queues are listed in docs/hub.md, section Worker and queue."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket

from procrastinate import App, PsycopgConnector
from procrastinate.worker import Worker

from evo_agents import __version__
from evo_agents.hub import jobs
from evo_agents.hub.blobs.core import BlobStore
from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.db import CONNECT_TIMEOUT, make_engine
from evo_agents.hub.log import redact_dsn
from evo_agents.hub.migrate import migrate
from evo_agents.hub.worker.job import HubContext as HubContext
from evo_agents.hub.worker.registry import register
from evo_agents.hub.worker.upkeep import remove_stale_uploads as remove_stale_uploads

log = logging.getLogger(__name__)

APPLICATION_NAME = "evo-agents-hub-worker"
SHUTDOWN_GRACE = 25.0
# Short: compose starts the new api only once the old worker-kg stopped (docs/hub-deployment.md).
KG_SHUTDOWN_GRACE = 25.0
KG_DRAIN_GRACE = 45 * 60.0
DRAIN_SIGNAL = signal.SIGUSR1
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)
SIDE_CONNECTIONS = 3
LEASE_CONCURRENCY = 1
HUB_CONCURRENCY = 4
DELIVERY_CONCURRENCY = 2
SIDE_WORKERS_CONCURRENCY = LEASE_CONCURRENCY + HUB_CONCURRENCY + DELIVERY_CONCURRENCY

queue = App(connector=PsycopgConnector())
register(queue)


def connector(config: HubConfig, concurrency: int) -> PsycopgConnector:
    return PsycopgConnector(
        conninfo=config.dsn,
        min_size=1,
        max_size=max(config.pool_max_size, concurrency + SIDE_WORKERS_CONCURRENCY + 4 * SIDE_CONNECTIONS),
        timeout=config.pool_timeout,
        kwargs={"application_name": APPLICATION_NAME, "connect_timeout": CONNECT_TIMEOUT},
        name="evo-hub-worker",
        close_returns=True,
    )


def shutdown_grace(queues: list[str] | None) -> float:
    return KG_SHUTDOWN_GRACE if queues and set(queues) == {jobs.KG_QUEUE} else SHUTDOWN_GRACE


async def workers(held: list[Worker] | None = None, **options) -> None:
    queues = options.get("queues")
    if queues and jobs.DEFAULT_QUEUE not in queues:
        queue.perform_import_paths()
        only = Worker(app=queue, install_signal_handlers=False, **options)
        if held is not None:
            held.append(only)
        await only.run()
        return
    lease = {
        **options,
        "name": f"{options.get('name') or 'worker'}-{jobs.LEASE}",
        "queues": [jobs.LEASE],
        "concurrency": LEASE_CONCURRENCY,
    }
    turns = {
        **options,
        "name": f"{options.get('name') or 'worker'}-{jobs.HUB_QUEUE}",
        "queues": [jobs.HUB_QUEUE],
        "concurrency": HUB_CONCURRENCY,
    }
    deliveries = {
        **options,
        "name": f"{options.get('name') or 'worker'}-{jobs.DELIVERY_QUEUE}",
        "queues": [jobs.DELIVERY_QUEUE],
        "concurrency": DELIVERY_CONCURRENCY,
    }
    running = [
        asyncio.ensure_future(queue.run_worker_async(install_signal_handlers=False, **each))
        for each in (options, lease, turns, deliveries)
    ]
    try:
        done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for each in running:
            each.cancel()
        await asyncio.gather(*running, return_exceptions=True)
    for each in done:
        each.result()


async def cut_running_jobs(each: Worker) -> None:
    await each._abort_running_jobs()  # noqa: SLF001 # what the worker does itself when its graceful timeout ends


async def work(**options) -> bool:
    loop = asyncio.get_running_loop()
    held: list[Worker] = []
    task = asyncio.ensure_future(workers(held, **options))
    received: list[str] = []
    draining: list[Worker] = []
    cuts: list[asyncio.Future] = []
    timers: list[asyncio.TimerHandle] = []

    def drain() -> None:
        if received or draining:
            return
        if not held:
            log.info("drain ignored: only a worker of the queue kg drains")
            return
        draining.append(held[0])
        held[0].shutdown_graceful_timeout = KG_DRAIN_GRACE
        log.info("drain requested", extra={"grace_s": held[0].shutdown_graceful_timeout})
        held[0].stop()

    def stop(signum: int) -> None:
        received.append(signal.Signals(signum).name)
        for each in STOP_SIGNALS:
            loop.remove_signal_handler(each)
        grace = options.get("shutdown_graceful_timeout", SHUTDOWN_GRACE)
        log.info("stop requested", extra={"signal": received[0], "grace_s": grace, "draining": bool(draining)})
        if draining:
            timers.append(
                loop.call_later(grace, lambda: cuts.append(asyncio.ensure_future(cut_running_jobs(draining[0]))))
            )
            return
        task.cancel()

    for each in STOP_SIGNALS:
        loop.add_signal_handler(each, stop, each)
    loop.add_signal_handler(DRAIN_SIGNAL, drain)
    try:
        await task
    except asyncio.CancelledError:
        if not received:
            raise
    finally:
        for each in STOP_SIGNALS:
            loop.remove_signal_handler(each)
        loop.remove_signal_handler(DRAIN_SIGNAL)
        for each in timers:
            each.cancel()
        await asyncio.gather(*cuts, return_exceptions=True)
    return bool(received or draining)


async def run(
    config: HubConfig,
    concurrency: int = 1,
    *,
    queues: list[str] | None = None,
    release_pass=None,
    loop_tick=None,
    memory_upkeep=None,
    entity_key=None,
    hub_turn=None,
    cron_pass=None,
    srs_proofs=None,
) -> int:
    from evo_agents.hub.server.credentials.models.sealing import Sealer
    from evo_agents.hub.server.forge.client.github_app import GitHubApp

    github_app = GitHubApp.from_config(config)
    try:
        curator_app = GitHubApp.from_config(config, curator=True)
    except Exception:
        if github_app is not None:
            await github_app.aclose()
        raise
    store = BlobStore.from_config(config)
    if store is None:
        for opened in (github_app, curator_app):
            if opened is not None:
                await opened.aclose()
        raise ValueError("the worker needs the blob store: " + ", ".join(config.blob_store_missing()))
    name = f"{socket.gethostname()}-{os.getpid()}"
    target = redact_dsn(config.dsn)
    log.info(
        "worker starting",
        extra={
            "version": __version__,
            "db": target,
            "data_dir": str(config.data_dir),
            "concurrency": concurrency,
            "queues": queues or "all",
            "bucket": store.bucket,
            "worker": name,
        },
    )
    try:
        try:
            config.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            result = await asyncio.to_thread(migrate, config.dsn)
        except Exception as exc:
            log.error("worker cannot start", extra={"db": target, "error": f"{type(exc).__name__}: {exc}"})
            return 1
        with queue.replace_connector(connector(config, concurrency)):
            try:
                await queue.open_async()
            except Exception as exc:
                log.error("worker cannot start", extra={"db": target, "error": f"{type(exc).__name__}: {exc}"})
                return 1
            engine = make_engine(queue.connector.pool)
            try:
                context = HubContext(
                    config,
                    queue.connector.pool,
                    store,
                    config.data_dir,
                    Sealer.from_config(config),
                    github_app,
                    engine,
                    curator_app,
                    release_pass,
                    loop_tick,
                    memory_upkeep,
                    entity_key,
                    hub_turn,
                    cron_pass,
                    srs_proofs,
                )
                log.info("worker ready", extra={"schema": ",".join(result.after), "applied": list(result.applied)})
                signalled = await work(
                    name=name,
                    concurrency=concurrency,
                    queues=queues,
                    shutdown_graceful_timeout=shutdown_grace(queues),
                    listen_notify=True,
                    additional_context={"hub": context},
                )
            finally:
                await engine.dispose()
                await queue.close_async()
    finally:
        store.close()
        for opened in (github_app, curator_app):
            if opened is not None:
                await opened.aclose()
    if not signalled:
        log.error("worker stopped without being asked to; see the lines above", extra={"db": target})
        return 1
    log.info("worker stopped, connection pool closed")
    return 0


def main(
    config: HubConfig,
    concurrency: int = 1,
    *,
    queues: list[str] | None = None,
    release_pass=None,
    loop_tick=None,
    memory_upkeep=None,
    entity_key=None,
    hub_turn=None,
    cron_pass=None,
    srs_proofs=None,
) -> int:
    if concurrency < 1:
        raise ValueError(f"concurrency must be at least 1, not {concurrency}")
    passes = {"release_pass": release_pass, "loop_tick": loop_tick, "memory_upkeep": memory_upkeep}
    passes["entity_key"], passes["hub_turn"], passes["cron_pass"] = entity_key, hub_turn, cron_pass
    passes["srs_proofs"] = srs_proofs
    return asyncio.run(run(config, concurrency, queues=queues, **passes))
