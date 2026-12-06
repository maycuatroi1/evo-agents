"""The files a run's agent sends to the run's outputs on the hub, checked against the hub's limits before they queue."""

from __future__ import annotations

import asyncio
import contextlib
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from evo_agents.hub import outputs
from evo_agents.hub.client import HubError
from evo_agents.worker.home import WorkerHome, WorkerStateError
from evo_agents.worker.outputs.queue import OutputQueue

ATTACH_WAIT_SECONDS = 110.0  # under the 2-minute limit of an agent's Bash call
WAIT_STEP = 0.1


@dataclass(frozen=True)
class File:
    path: Path
    name: str
    media_type: str
    size: int


def checked_files(paths: list[str], most: int, *, interactive: bool = False) -> list[File]:
    if not paths or len(paths) > most:
        raise WorkerStateError(f"give 1 to {most} files")
    found = []
    for raw in paths:
        path = Path(raw)
        try:
            size = path.stat().st_size
        except OSError as exc:
            raise WorkerStateError(f"cannot read {raw}: {exc.strerror or exc}") from None
        if not path.is_file():
            raise WorkerStateError(f"{raw} is not a file")
        if size > outputs.MAX_FILE_BYTES:
            raise WorkerStateError(f"{raw} has {size} bytes, and an output is at most {outputs.MAX_FILE_BYTES} bytes")
        try:
            name = outputs.check_name(path.name)
        except ValueError as exc:
            raise WorkerStateError(f"{raw}: {exc}") from None
        media_type = outputs.guess_media_type(name)
        problem = outputs.interactive_problem(media_type, size) if interactive else None
        if problem is not None:
            raise WorkerStateError(f"{raw} cannot be an interactive answer: {problem}")
        found.append(File(path, name, media_type, size))
    return found


def _settings(home: WorkerHome, run_id: int) -> dict | None:
    try:
        from evo_agents.worker import hubapi
    except ImportError:
        return None
    config, token = home.load_config(), home.load_token()

    async def go() -> dict:
        async with hubapi.new_session() as session:
            return await hubapi.WorkerHub(config.url, token, session).output_settings(run_id)

    try:
        return asyncio.run(go())
    except hubapi.Unreachable:
        return None
    except hubapi.HubProblem as exc:
        raise HubError(f"the hub takes no outputs of run {run_id}: {exc}", exc.status, exc.code) from None


def check_room(home: WorkerHome, run_id: int, files: list[File]) -> None:
    settings = _settings(home, run_id)
    if settings is None:
        print("warning: the hub did not answer; the worker sends the files once it does", file=sys.stderr)
        return
    most_bytes = int(settings.get("max_file_bytes") or outputs.MAX_FILE_BYTES)
    big = next((file for file in files if file.size > most_bytes), None)
    if big is not None:
        raise WorkerStateError(f"{big.path} has {big.size} bytes, and an output is at most {most_bytes} bytes")
    count, held = int(settings.get("outputs") or 0), int(settings.get("bytes") or 0)
    most_outputs = int(settings.get("max_outputs") or outputs.MAX_RUN_OUTPUTS)
    if count + len(files) > most_outputs:
        raise WorkerStateError(f"run {run_id} holds {count} outputs, and a run holds at most {most_outputs}")
    most_run = int(settings.get("max_run_bytes") or outputs.MAX_RUN_BYTES)
    if held + sum(file.size for file in files) > most_run:
        raise WorkerStateError(f"run {run_id} holds {held} bytes of outputs, and a run holds at most {most_run}")


def request_scan(home: WorkerHome, run_id: int) -> None:
    with contextlib.suppress(OSError):
        OutputQueue(home, run_id).put_scan()


def attached(home: WorkerHome, run_id: int, paths: list[str] | None, *, interactive: bool = False) -> dict:
    if not paths:
        if interactive:
            raise WorkerStateError("--interactive marks the files of --attach: give the HTML file with --attach")
        return {}
    files = checked_files(paths, outputs.MAX_ATTACHED, interactive=interactive)
    check_room(home, run_id, files)
    queue = OutputQueue(home, run_id)
    waiting = {
        queue.put_file(f.path, name=f.name, media_type=f.media_type, wait=True, interactive=interactive): f
        for f in files
    }
    found: dict[str, int] = {}
    deadline = time.monotonic() + ATTACH_WAIT_SECONDS
    while len(found) < len(waiting):
        for item_id, file in waiting.items():
            answer = None if item_id in found else queue.answer(item_id)
            if answer is None:
                continue
            if not isinstance(answer.get("output_id"), int):
                raise WorkerStateError(f"{file.path} was not attached: {answer.get('error') or 'the hub took none'}")
            found[item_id] = answer["output_id"]
        if len(found) < len(waiting) and time.monotonic() > deadline:
            raise WorkerStateError(
                f"the worker did not send the attachments within {ATTACH_WAIT_SECONDS:g}s (the hub did not answer, or the run "
                "ended); it sends them to the run's outputs later: ask again without --attach"
            )
        time.sleep(WAIT_STEP)
    return {"output_ids": [found[item_id] for item_id in waiting]}
