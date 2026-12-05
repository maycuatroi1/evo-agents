"""An in-memory hub of the worker protocol for the daemon's tests that need no Postgres: an aiohttp server on
127.0.0.1 that answers the routes of ``/v1/worker/*`` a daemon and the commands of a plan run's agent call, with the
rules of the real hub that those tests lean on (the transition table with the worker as actor, a waiting report only
with a decision open or an answer not taken, a step done only with verify results that all exited 0).

It holds the worker's end of a run's browser live view too (WS /v1/worker/runs/{id}/browser, ``BrowserLink``): the
test reads the frames the broker sends and sends it the hub's and the viewer's.

It serves the bundles of skills too, as the blob store does through a presigned GET (``/blobs/<sha256>``, no worker
token), for the author runs it queues with ``skills``.

The test drives the rest: it queues runs, answers decisions (an answer to a parked run queues the run that resumes it,
pinned, with ``resume_of_run_id`` and the session, as ``decisions._resume`` does; for a parked author run, only once
none of its decisions is open, the run that resumes it taking the answers its inbox holds), parks a waiting run as
the reaper would, sets what a run's ask for credentials gets (``leases``, nothing by default), and reads what the
worker sent.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import itertools
import json
import secrets
from datetime import UTC, datetime, timedelta

from aiohttp import WSMsgType, web

from evo_agents.hub.credentials import requests as credential_requests
from evo_agents.hub.curator.history import HISTORY_KEY_HEADER
from evo_agents.hub.curator.judge import JUDGE_KEY_HEADER
from evo_agents.hub.curator.probes import PROBE_KEY_HEADER
from evo_agents.hub.curator.replay import REPLAY_KEY_HEADER
from evo_agents.hub.runs import core as runs
from evo_agents.hub.runs import prompts as run_prompts

TOKEN = "evw_" + "f" * 43


class BrowserLink:
    """One connection of a run's broker to the hub, as the test sees it."""

    def __init__(self, socket: web.WebSocketResponse):
        self.socket = socket
        self.frames: asyncio.Queue[bytes] = asyncio.Queue()  # binary frames the broker sent, in order
        self.closed = asyncio.Event()
        self.close_code: int | None = None

    async def send(self, data: bytes) -> None:
        await self.socket.send_bytes(data)

    async def next(self, timeout: float = 10.0) -> bytes:
        return await asyncio.wait_for(self.frames.get(), timeout)


def _now() -> str:
    return datetime.now(UTC).isoformat()


class FakeHub:
    def __init__(self, project: str = "demo"):
        self.project = project
        self.plans: dict[str, dict] = {}  # plan id -> {"body", "revision"}
        self.runs: dict[int, dict] = {}  # run id -> {"spec", "state", "moves", "events", ...}
        self.queue: list[int] = []
        self.decisions: dict[int, dict] = {}
        self.inbox: dict[int, list[dict]] = {}
        self.quiet_finish = False  # an answer that ends the run asks no finish of the heartbeat: its message alone says
        self.notices: list[dict] = []
        self.backups: list[dict] = []  # what `evo-agents worker backup` recorded, with the run's id
        self.autonomy_acts: list[dict] = []  # what the hook of autonomy asked, with the run's id
        self.autonomy_answer: dict = {"mode": "notify", "told": True, "answered": False}  # the answer to each
        self.doctor_reports: list[dict] = []  # what the daemon's doctor sent (POST /v1/worker/doctor)
        self.step_reports: list[dict] = []
        self.findings: list[dict] = []  # what the agent of a review run recorded, with the run's id
        self.proposals: list[dict] = []
        self.playbook: list[dict] = []  # the deltas of the playbook the agent of a review run wrote
        self.plan_puts: list[dict] = []  # what the agent of an author run put, with the run's id and the status
        self.verdicts: list[dict] = []  # what the judge runs posted, with the run's id
        # what the agent of a run did in group chats and what the daemon of a chat run or a task run told of its
        # pushes: each with the run's id and the route (chat/messages, chat/reactions, chat/mentions, chats,
        # chat/pulls, chat/repos, task/pulls, release/branch)
        self.chat_calls: list[dict] = []
        # the repos of the project, which a chat run's daemon may open in the run (chat/repos); None: any repo
        self.project_repos: list[str] | None = None
        self.judge_inputs: dict[int, dict] = {}  # run id -> what GET .../judge answers it
        self.judge_reads: list[int] = []  # the judge runs that read their inputs, in order
        self.judge_routes: list[str] = []  # judge or merge-judge, of each read
        self.judge_keys: dict[int, str] = {}  # run id -> the key its claim hands the daemon, which its routes take
        self.judge_refused: list[tuple[str, int]] = []  # (route, run id) of each ask without the run's key
        self.replays: list[dict] = []  # what the replay runs posted, with the run's id
        self.replay_keys: dict[int, str] = {}  # run id -> the key its claim hands the daemon
        self.probes: list[dict] = []  # what the probe runs posted, with the run's id
        self.probe_keys: dict[int, str] = {}
        # A history run's items, each {item, kind, source, fingerprint, lines, anchors, cut, excerpt}, handed out in
        # order until reported; the groups that have no name and those named, which ``clusters`` hands; what its
        # reports said (each with the run's id), and each ask of .../history/next (its body).
        self.history_items: list[dict] = []
        self.history_groups: list[dict] = []
        self.history_named: list[dict] = []
        self.history_reports: list[dict] = []
        self.history_asks: list[dict] = []
        self.history_keys: dict[int, str] = {}
        self.history_batch = 6
        self.history_next_failures = 0  # asks of .../history/next answered 503 before the hub answers them
        self.last_heartbeat: dict | None = None
        self.leases: dict[int, dict] = {}  # run id -> the {leases, missing} its ask for credentials gets
        self.clone_origins: dict[str, str] = {}  # repo -> the origin a project lists for it, which a chat run may clone
        self.credential_calls: list[tuple[str, int]] = []  # ("ask" or "give back", run id), in order
        # What the worker said of its agent's usage limit (POST .../rate-limit), with the run's id, and what a rejected
        # (or unauthorized) report gets: run id -> the answers in order, each with ``leases``, the run's next leases on
        # a failover; a run without answers is told stop. ``rate_limit_route`` False answers 404, as a hub older than
        # the route.
        self.rate_limits: list[dict] = []
        self.rate_limit_answers: dict[int, list[dict]] = {}
        self.rate_limit_route = True
        self.heartbeats = 0
        # the worker's settings each heartbeat answer carries ({slots, name, labels}); None: none, as a hub before 0026
        self.settings: dict | None = None
        # the declarations of plugins' runtimes each heartbeat answer carries (plugin_runtimes); empty: the key left out
        self.plugin_runtimes: list[dict] = []
        # the projects whose graph the worker keeps fresh, each {project, received_at}, that each heartbeat answer of a
        # daemon saying kg_sync carries (kg_sync); empty: the key left out
        self.kg_duties: list[dict] = []
        # the hub's read of nightly ({commit, read_at}) and the owner's open Update now ({requested_at}) each heartbeat
        # answer carries; None: the key left out, as a hub before 0065, or one that has not read nightly yet
        self.nightly: dict | None = None
        self.update_now: dict | None = None
        # the owner's open Install browser ({requested_at}) each heartbeat answer of a daemon saying browser_install
        # carries; None: the key left out
        self.browser_install: dict | None = None
        self.outdated = False  # True: every worker call gets 426, as a hub that no longer speaks the daemon's protocol
        self.claims_open = 0  # long polls of /v1/worker/claim not answered yet, a stopped daemon's last one among them
        self.heartbeat_bodies: list[dict] = []  # every heartbeat the worker sent, in order
        self.blobs: dict[str, bytes] = {}  # sha256 -> the bytes /blobs/<sha256> answers, a skill's bundle
        self.blob_reads: list[str] = []
        # The outputs of runs (docs/workers.md, Outputs): run id -> the outputs recorded, in order, each as the hub
        # answers one; the bytes PUT to the uploads, by SHA-256; the project's switch of tool images, the limits the
        # settings answer and hold, and the calls of output-uploads and outputs left to answer 503 (a hub that is down)
        self.outputs: dict[int, list[dict]] = {}
        self.output_bytes: dict[str, bytes] = {}
        self.output_calls: list[tuple[str, int]] = []  # (route, run id) of each call of the outputs
        self.tool_images = True
        self.output_limits = {"max_file_bytes": 200 * 1024 * 1024, "max_outputs": 500, "max_run_bytes": 1024**3}
        self.outputs_down = 0
        self.verdicts_down = 0  # posts of a verdict left to answer 502, as a hub that redeploys
        self.judge_inputs_down = 0  # reads of a judge run's inputs left to answer 502
        self.browser_links: dict[int, list[BrowserLink]] = {}  # run id -> the broker's connections, in order
        self.browser_link_seen = asyncio.Event()
        self.browser_refusal: int | None = None  # a code to close the broker's end with as soon as it connects
        self.output_routes = True  # False: 404, as a hub older than the outputs
        self._output_tickets: dict[str, tuple[str, int]] = {}  # upload id -> (sha256, size)
        # The files people attached to messages (plan chat-attachments): id -> {meta, data}, as ``attach`` makes them;
        # each read of GET .../attachments/{aid}/content (run id, attachment id), those left to answer 503, and the
        # messages chat/read answers (each with its ``attachments``)
        self.files: dict[int, dict] = {}
        self.file_reads: list[tuple[int, int]] = []
        self.files_down: set[int] = set()
        self.read_messages: list[dict] = []
        self._file_ids = itertools.count(301)
        self._output_ids = itertools.count(1)
        self._ids = itertools.count(101)
        self._messages = itertools.count(1)
        self._decision_ids = itertools.count(1)
        self._queued = asyncio.Event()
        self._runner: web.AppRunner | None = None
        self.url = ""

    # The server

    async def _blob(self, request: web.Request) -> web.StreamResponse:
        sha = request.match_info["sha"]
        self.blob_reads.append(sha)
        if sha not in self.blobs:
            return web.Response(status=404)
        return web.Response(body=self.blobs[sha], content_type="application/gzip")

    async def start(self) -> str:
        app = web.Application(middlewares=[self._auth])
        get, post = web.get, web.post
        app.add_routes(
            [
                post("/v1/worker/claim", self._claim),
                post("/v1/worker/heartbeat", self._heartbeat),
                post("/v1/worker/doctor", self._doctor),
                post("/v1/worker/runs/{id}/state", self._state),
                post("/v1/worker/runs/{id}/events", self._events),
                post("/v1/worker/runs/{id}/inbox", self._inbox),
                post("/v1/worker/runs/{id}/chat", self._chat),
                post("/v1/worker/runs/{id}/chat/{route}", self._in_chats),
                post("/v1/worker/runs/{id}/chats", self._in_chats),
                post("/v1/worker/runs/{id}/triage/{route}", self._in_triage),
                post("/v1/worker/runs/{id}/task/pulls", self._task_pulls),
                post("/v1/worker/runs/{id}/release/branch", self._release_branch),
                post("/v1/worker/runs/{id}/uploads", self._uploads),
                get("/v1/worker/runs/{id}/plan", self._plan),
                web.put("/v1/worker/runs/{id}/plan", self._put_plan),
                post("/v1/worker/runs/{id}/steps/{key}", self._step),
                post("/v1/worker/runs/{id}/decisions", self._decision),
                post("/v1/worker/runs/{id}/waits", self._wait),
                post("/v1/worker/runs/{id}/notices", self._notice),
                post("/v1/worker/runs/{id}/backups", self._backup),
                post("/v1/worker/runs/{id}/autonomy-acts", self._autonomy_act),
                post("/v1/worker/runs/{id}/findings", self._finding),
                post("/v1/worker/runs/{id}/proposals", self._proposal),
                post("/v1/worker/runs/{id}/playbook", self._playbook),
                get("/v1/worker/runs/{id}/judge", self._judge),
                post("/v1/worker/runs/{id}/verdict", self._verdict),
                get("/v1/worker/runs/{id}/merge-judge", self._judge),
                post("/v1/worker/runs/{id}/merge-verdict", self._verdict),
                post("/v1/worker/runs/{id}/replay", self._replay),
                post("/v1/worker/runs/{id}/probe", self._probe),
                post("/v1/worker/runs/{id}/history/next", self._history_next),
                post("/v1/worker/runs/{id}/history/report", self._history_report),
                post("/v1/worker/runs/{id}/credentials", self._credentials),
                web.delete("/v1/worker/runs/{id}/credentials", self._give_back),
                post("/v1/worker/runs/{id}/rate-limit", self._rate_limit),
                get("/blobs/{sha}", self._blob),
                get("/v1/worker/runs/{id}/output-settings", self._output_settings),
                get("/v1/worker/runs/{id}/attachments/{aid}/content", self._attachment),
                post("/v1/worker/runs/{id}/output-uploads", self._output_uploads),
                post("/v1/worker/runs/{id}/outputs", self._record_outputs),
                web.put("/uploads/{upload}", self._put_upload),
                get("/v1/worker/runs/{id}/browser", self._browser),
            ]
        )
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        return self.url

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()

    @web.middleware
    async def _auth(self, request: web.Request, handler):
        if request.path.startswith(("/blobs/", "/uploads/")):  # a presigned GET or PUT: the URL is the credential
            return await handler(request)
        if request.headers.get(runs.PROTOCOL_HEADER) != runs.PROTOCOL_VERSION or self.outdated:
            return _error(426, "upgrade_required", "the worker protocol header is missing")
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            return _error(401, "unauthorized", "not a worker token")
        return await handler(request)

    async def _browser(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse(max_msg_size=4 * 1024 * 1024)
        await socket.prepare(request)
        link = BrowserLink(socket)
        self.browser_links.setdefault(int(request.match_info["id"]), []).append(link)
        self.browser_link_seen.set()
        if self.browser_refusal is not None:
            await socket.close(code=self.browser_refusal, message=b"refused by the test")
        async for message in socket:
            if message.type == WSMsgType.BINARY:
                link.frames.put_nowait(message.data)
        link.close_code = socket.close_code
        link.closed.set()
        return socket

    async def browser_link(self, run_id: int, timeout: float = 30.0, index: int = 0) -> BrowserLink:
        """The ``index``-th connection of run ``run_id``'s broker, once it is there."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while len(self.browser_links.get(run_id, ())) <= index:
            if loop.time() > deadline:
                raise TimeoutError(f"run {run_id}'s browser did not connect {index + 1} times")
            await asyncio.sleep(0.05)
        return self.browser_links[run_id][index]

    # What the test does

    def put_plan(self, body: dict) -> None:
        held = self.plans.get(body["id"])
        self.plans[body["id"]] = {"body": copy.deepcopy(body), "revision": (held["revision"] + 1) if held else 1}

    def queue_run(self, **spec) -> int:
        run_id = next(self._ids)
        self.runs[run_id] = {"spec": spec | {"id": run_id}, "state": "queued", "moves": [], "events": []}
        self.inbox[run_id] = []
        self.queue.append(run_id)
        self._queued.set()
        return run_id

    def queue_plan_run(
        self,
        plan_id: str,
        repos: list[dict],
        *,
        resume_of: int | None = None,
        session_id: str | None = None,
        **extra,
    ) -> int:
        held = self.plans[plan_id]
        spec = {
            "kind": "plan",
            "project": self.project,
            "plan_id": plan_id,
            "step_key": None,
            "title": held["body"].get("title") or plan_id,
            "plan_revision": held["revision"],
            "attempt": 1,
            "max_attempts": 3,
            "parent_run_id": None,
            "resume_of_run_id": resume_of,
            "session_id": session_id,
            "runtime": "claude-code",
            "model": None,
            "mode": "headless",
            "approval": "auto",
            "timeout_min": 120,
            "repo": None,
            "branch": None,
            "repos": repos,
            "lease_expires_at": _now(),
            "prompt": run_prompts.build_plan_prompt(held["body"], repos),
            "plan": {"revision": held["revision"], "body": copy.deepcopy(held["body"])},
        }
        return self.queue_run(**(spec | extra))  # ``extra`` may name the attempt, as the next one of a lost run

    def queue_step_run(self, plan_id: str, key: str, repo: str, branch: str) -> int:
        held = self.plans[plan_id]
        step = next(item for item in held["body"]["steps"] if str(item["id"]) == key)
        return self.queue_run(
            kind="step",
            project=self.project,
            plan_id=plan_id,
            step_key=key,
            title=step.get("title"),
            plan_revision=held["revision"],
            attempt=1,
            max_attempts=3,
            parent_run_id=None,
            resume_of_run_id=None,
            session_id=None,
            runtime="claude-code",
            model=None,
            mode="headless",
            approval="auto",
            timeout_min=60,
            repo=repo,
            branch=branch,
            repos=None,
            lease_expires_at=_now(),
            prompt=run_prompts.build_prompt(held["body"], step, {"repo": repo, "branch": branch}),
            plan=None,
            verify=runs.verify_of(step),
        )

    def queue_review_run(self, repos: list[str], prompt: str = "Review the project.", **extra) -> int:
        """A review run over ``repos``, as the night shift queues it."""
        return self.queue_run(
            kind="review",
            project=self.project,
            plan_id="",
            step_key=None,
            title="Review of the night of 2026-10-08",
            plan_revision=None,
            attempt=1,
            max_attempts=3,
            parent_run_id=None,
            resume_of_run_id=None,
            session_id=None,
            runtime="claude-code",
            model=None,
            mode="headless",
            approval="auto",
            timeout_min=60,
            repo=None,
            branch=None,
            repos=[{"repo": name, "branch": None} for name in repos],
            lease_expires_at=_now(),
            prompt=prompt,
            plan=None,
            **extra,
        )

    def queue_judge_run(self, repo: str, curator: dict, inputs: dict, prompt: str = "Judge the change.") -> int:
        """A judge run of the change ``curator`` names, in ``repo``, as the night shift queues it; ``inputs`` is what
        its GET .../judge answers, to the run's own key alone, which its claim hands the daemon."""
        key = secrets.token_urlsafe(16)
        run_id = self.queue_run(
            kind="judge",
            project=self.project,
            plan_id="curator-1-change",
            step_key=None,
            title="Judge of the Curator's change #1",
            plan_revision=1,
            attempt=1,
            max_attempts=1,
            parent_run_id=None,
            resume_of_run_id=None,
            session_id=None,
            runtime="claude-code",
            model="sonnet",
            mode="headless",
            approval="auto",
            timeout_min=60,
            repo=None,
            branch=None,
            repos=[{"repo": repo, "branch": curator.get("branch")}],
            lease_expires_at=_now(),
            prompt=prompt,
            plan=None,
            curator={"role": "judge", **curator, "judge_key": key},
        )
        self.judge_inputs[run_id] = inputs
        self.judge_keys[run_id] = key
        return run_id

    def queue_replay_run(self, repos: list[dict], curator: dict, prompt: str = "Do the step again.", **extra) -> int:
        """A replay run of the task and the change ``curator`` names, over ``repos``, as the night shift queues it; its
        claim hands the daemon the run's own key, which POST .../replay takes."""
        key = secrets.token_urlsafe(16)
        run_id = self.queue_run(
            kind="replay",
            project=self.project,
            plan_id="curator-1-change",
            step_key=None,
            title="Replay of fleet#3 for the Curator's change #1",
            plan_revision=1,
            attempt=1,
            max_attempts=1,
            parent_run_id=None,
            resume_of_run_id=None,
            session_id=None,
            runtime="claude-code",
            model="opus",
            mode="headless",
            approval="auto",
            timeout_min=60,
            repo=None,
            branch=None,
            repos=repos,
            lease_expires_at=_now(),
            prompt=prompt,
            plan=None,
            curator={"role": "replay", **curator, "replay_key": key},
            **extra,
        )
        self.replay_keys[run_id] = key
        return run_id

    def queue_probe_run(
        self, repos: list[dict], curator: dict, *, runtime: str = "claude-code", model: str | None = "opus", **extra
    ) -> int:
        """A probe run of the probe and the change ``curator`` names, over ``repos``, as the night shift queues it; its
        claim hands the daemon the run's own key, which POST .../probe takes."""
        key = secrets.token_urlsafe(16)
        run_id = self.queue_run(
            kind="probe",
            project=self.project,
            plan_id="curator-1-change",
            step_key=None,
            title="Probe #5 of the Curator's change #1",
            plan_revision=1,
            attempt=1,
            max_attempts=1,
            parent_run_id=None,
            resume_of_run_id=None,
            session_id=None,
            runtime=runtime,
            model=model,
            mode="headless",
            approval="auto",
            timeout_min=60,
            repo=None,
            branch=None,
            repos=repos,
            lease_expires_at=_now(),
            prompt="This probe run probes the change.",
            plan=None,
            curator={"role": "probe", **curator, "probe_key": key},
            **extra,
        )
        self.probe_keys[run_id] = key
        return run_id

    def queue_history_run(self, budget: dict | None = None, model: str = "haiku", **extra) -> int:
        """A history run of the night, as the night shift queues it, on no plan and no repo; its claim hands the daemon
        the run's own key, which its routes take."""
        key = secrets.token_urlsafe(16)
        spec = {"batch_items": self.history_batch, "batch_chars": 60_000, "batch_turns": 4, "naming_share": 0.1}
        run_id = self.queue_run(
            kind="history",
            project=self.project,
            plan_id=None,
            step_key=None,
            title="History of the night of 2026-10-08",
            plan_revision=None,
            attempt=1,
            max_attempts=1,
            parent_run_id=None,
            resume_of_run_id=None,
            session_id=None,
            runtime="claude-code",
            model=model,
            mode="headless",
            approval="auto",
            timeout_min=60,
            repo=None,
            branch=None,
            repos=None,
            lease_expires_at=_now(),
            prompt="This history run reads the project's history.",
            plan=None,
            budget=budget,
            curator={"role": "history", "protected_paths": [], "history": spec, "history_key": key},
            **extra,
        )
        self.history_keys[run_id] = key
        return run_id

    def add_skill(self, name: str, version: int, bundle: bytes, *, sha256: str | None = None) -> dict:
        """A skill's bundle served at /blobs/<sha256>, and the ticket an author run's claim hands for it; ``sha256``
        names another digest in the ticket than the bundle's, as a hub that recorded another bundle would."""
        digest = hashlib.sha256(bundle).hexdigest()
        self.blobs[digest] = bundle
        return {
            "name": name,
            "scope": "global",
            "version": version,
            "sha256": sha256 or digest,
            "size": len(bundle),
            "url": f"{self.url}/blobs/{digest}?X-Amz-Signature=fake",
            "expires_at": (datetime.now(UTC) + timedelta(minutes=15)).isoformat(),
        }

    def queue_author_run(
        self,
        repos: list[str],
        skills: list[dict],
        prompt: str = "Write the plan.",
        runtime: str = "claude-code",
        plan_id: str = "",
        *,
        resume_of: int | None = None,
        session_id: str | None = None,
    ) -> int:
        """An author run over ``repos`` (the harness first) with the skill tickets ``skills``, as the hub hands it; of
        plan ``plan_id`` when it revises one; going on from parked author run ``resume_of`` in ``session_id``."""
        return self.queue_run(
            kind="author",
            project=self.project,
            plan_id=plan_id,
            step_key=None,
            title="Plan from: a wait helper",
            plan_revision=None,
            attempt=1,
            max_attempts=3,
            parent_run_id=None,
            resume_of_run_id=resume_of,
            session_id=session_id,
            runtime=runtime,
            model=None,
            mode="headless",
            approval="auto",
            timeout_min=120,
            repo=None,
            branch=None,
            repos=[{"repo": name, "branch": None} for name in repos],
            lease_expires_at=_now(),
            prompt=prompt,
            plan=None,
            skills=skills,
        )

    def queue_chat_run(
        self,
        repos: list[str],
        prompt: str = "You are @reviewer. Answer the message.",
        *,
        resume_of: int | None = None,
        session_id: str | None = None,
        branch: str | None = None,
        runtime: str = "claude-code",
        attachments: list[dict] | None = None,
        chat_message_id: int | None = None,
        attempt: int = 1,
        parent_run_id: int | None = None,
        lost_attempt: dict | None = None,
    ) -> int:
        """A chat run over ``repos`` on the branch ``branch`` (chat/<its id> by default), as the hub hands it; going on
        in the session of chat run ``resume_of``; opened by chat message ``chat_message_id`` with its files
        ``attachments``; attempt ``attempt`` of the run ``parent_run_id``, naming the lost attempt ``lost_attempt``
        (``RunSpec.lost_attempt``) when the hub lost that run on this worker."""
        run_id = self.queue_run(
            kind="chat",
            project=self.project,
            plan_id="",
            step_key=None,
            title="@reviewer in Release talk: fix the wait",
            plan_revision=None,
            attempt=attempt,
            max_attempts=3,
            parent_run_id=parent_run_id,
            resume_of_run_id=resume_of,
            session_id=session_id,
            runtime=runtime,
            model=None,
            mode="headless",
            approval="auto",
            timeout_min=60,
            repo=None,
            branch=None,
            repos=[],
            lease_expires_at=_now(),
            prompt=prompt,
            plan=None,
        )
        spec = self.runs[run_id]["spec"]
        spec["branch"] = branch or f"chat/{run_id}"  # before the claim: nothing awaits in between
        spec["repos"] = [{"repo": name, "branch": spec["branch"]} for name in repos]
        spec["attachments"] = list(attachments or [])
        spec["chat_message_id"] = chat_message_id
        if lost_attempt is not None:
            spec["lost_attempt"] = lost_attempt
        return run_id

    def queue_task_run(
        self, repos: list[str], prompt: str = "You are @triager. Fix the wait.", *, runtime: str = "claude-code"
    ) -> int:
        """A task run over ``repos`` on the branch task/<its id>, as the hub hands it when a plugin dispatches it."""
        run_id = self.queue_run(
            kind="task",
            project=self.project,
            plan_id="",
            step_key=None,
            title="triage: fix the wait",
            plan_revision=None,
            attempt=1,
            max_attempts=3,
            parent_run_id=None,
            resume_of_run_id=None,
            session_id=None,
            runtime=runtime,
            model=None,
            mode="headless",
            approval="auto",
            timeout_min=60,
            repo=None,
            branch=None,
            repos=[],
            lease_expires_at=_now(),
            prompt=prompt,
            plan=None,
        )
        spec = self.runs[run_id]["spec"]
        spec["branch"] = f"task/{run_id}"  # before the claim: nothing awaits in between
        spec["repos"] = [{"repo": name, "branch": spec["branch"]} for name in repos]
        return run_id

    def queue_question_run(
        self, repos: list[str], prompt: str = "You are @helper. Answer the question.", *, runtime: str = "claude-code"
    ) -> int:
        """A question run over ``repos`` on no branch, with one attempt, as the hub hands it when a core plugin asks an
        agent type of its own (``question_dispatch``)."""
        run_id = self.queue_task_run(repos, prompt, runtime=runtime)
        spec = self.runs[run_id]["spec"]
        spec.update(kind="question", title="question to agent type helper", max_attempts=1, branch=None)
        spec["repos"] = [{"repo": name} for name in repos]
        return run_id

    def queue_release_run(
        self, repo: str, start: str, prompt: str = "Cut the next release.", *, runtime: str = "claude-code"
    ) -> int:
        """A release run of cycle 7 in mode cut on ``repo`` from commit ``start``, as the hub hands it when a check
        of the release schedule opens a cycle."""
        return self.queue_run(
            kind="release",
            project=self.project,
            plan_id="",
            step_key=None,
            title=f"Release {repo}: cut nightly at {start[:12]} since v0.24.0",
            plan_revision=None,
            attempt=1,
            max_attempts=1,
            parent_run_id=None,
            resume_of_run_id=None,
            session_id=None,
            runtime=runtime,
            model=None,
            mode="headless",
            approval="auto",
            timeout_min=60,
            repo=None,
            branch=None,
            repos=[{"repo": repo, "branch": None}],
            lease_expires_at=_now(),
            prompt=prompt,
            plan=None,
            release={
                "cycle_id": 7,
                "mode": "cut",
                "repo": repo,
                "start_commit": start,
                "base_tag": "v0.24.0",
                "tag_prefix": "v",
                "red_tag": None,
            },
        )

    def queue_command_run(self, command: str, repo: str | None = None, *, timeout_min: int = 30) -> int:
        """A command run of ``command`` in a worktree of ``repo``, or in an empty directory when None, as the hub hands
        it when a cron job fires (``evo_agents.hub.server.command_dispatch``): no prompt, no model, one attempt."""
        return self.queue_run(
            kind="command",
            project=self.project,
            plan_id="",
            step_key=None,
            title=f"cron nightly: {command[:80]}",
            plan_revision=None,
            attempt=1,
            max_attempts=1,
            parent_run_id=None,
            resume_of_run_id=None,
            session_id=None,
            runtime="any",
            model=None,
            mode="headless",
            approval="auto",
            timeout_min=timeout_min,
            repo=None,
            branch=None,
            repos=[{"repo": repo}] if repo else None,
            lease_expires_at=_now(),
            prompt="",
            plan=None,
            command=command,
        )

    def attach(self, name: str, data: bytes, media_type: str = "text/plain", *, sha256: str | None = None) -> dict:
        """A file a person uploaded, as a message lists it (id, name, media_type, size, sha256); ``sha256`` other
        than its bytes', as a hub whose blob went bad."""
        file_id = next(self._file_ids)
        meta = {
            "id": file_id,
            "name": name,
            "media_type": media_type,
            "size": len(data),
            "sha256": sha256 or hashlib.sha256(data).hexdigest(),
        }
        self.files[file_id] = {"meta": meta, "data": data}
        return dict(meta)

    def thread_reply(self, run_id: int, text: str, attachments: list[dict] | None = None) -> int:
        """A message to the agent of chat run ``run_id`` in its thread, as the hub leaves it in the run's inbox; its
        id there."""
        message_id = next(self._messages)
        message = {"id": message_id, "text": text, "decision_id": None, "delivered": False}
        self.inbox[run_id].append(message | {"attachments": list(attachments or [])})
        return message_id

    def answer(self, decision_id: int, option: str) -> int:
        """Answer a decision as its run's owner; the run whose inbox took the answer."""
        decision = self.decisions[decision_id]
        assert decision["state"] == "open", decision
        decision.update(state="answered", answer=option)
        run_id = decision["run_id"]
        run = self.runs[run_id]
        text = f"Answer to decision #{decision_id} ({decision['category']}): {decision['question']}\n"
        text += f"Chosen option: {option}."
        answer = {"id": next(self._messages), "text": text, "decision_id": decision_id, "delivered": False}
        chosen = next((item for item in decision.get("options") or [] if item["key"] == option), {})
        if chosen.get("ends_run") is True:  # as resume.end_by_answer: nothing resumes the run, it ends
            if run["state"] == "parked":
                self._move(run_id, "done")
            elif not self.quiet_finish:  # the heartbeat says finish; quiet, only the answer's ends_run does
                run["finish"] = True
            self.inbox[run_id].append(answer | {"ends_run": True})
            return run_id
        if run["state"] == "parked" and run["spec"]["kind"] == "author":
            self.inbox[run_id].append(answer)
            if any(d["run_id"] == run_id and d["state"] == "open" for d in self.decisions.values()):
                return run_id  # it waits in the parked run's inbox until the last answer, or a reply
            return self._resume_author(run_id)
        if run["state"] == "parked":
            spec = run["spec"]
            kept = {"session_per_step": True} if spec.get("session_per_step") else {}  # as the hub's resume keeps it
            if spec["kind"] == "task":
                new_id = self._resume_task(run_id)
            else:
                new_id = self.queue_plan_run(
                    spec["plan_id"], spec["repos"], resume_of=run_id, session_id=run.get("session_id"), **kept
                )
            self._move(run_id, "done")
            run["resumed_by"] = new_id
            for other in self.decisions.values():
                if other["run_id"] == run_id and other["state"] == "open":
                    other["run_id"] = new_id
            run_id = new_id
        self.inbox[run_id].append(answer)
        return run_id

    def _resume_task(self, run_id: int) -> int:
        """Queue the task run that resumes parked task run ``run_id``: its prompt, branch and repos, in its session."""
        run = self.runs[run_id]
        spec = run["spec"]
        new_id = self.queue_task_run([], spec["prompt"], runtime=spec["runtime"])
        new = self.runs[new_id]["spec"]
        new.update(
            branch=spec["branch"],
            repos=copy.deepcopy(spec["repos"]),
            resume_of_run_id=run_id,
            session_id=run.get("session_id"),
        )
        return new_id

    def _resume_author(self, run_id: int) -> int:
        """Queue the author run that resumes parked author run ``run_id`` on the same terms, with its open decisions and
        the messages of its inbox not delivered yet; the new run's id."""
        run = self.runs[run_id]
        spec = run["spec"]
        new_id = self.queue_author_run(
            [item["repo"] for item in spec["repos"]],
            spec.get("skills") or [],
            prompt=spec["prompt"],
            plan_id=spec["plan_id"],
            resume_of=run_id,
            session_id=run.get("session_id"),
        )
        self._move(run_id, "done")
        run["resumed_by"] = new_id
        for other in self.decisions.values():
            if other["run_id"] == run_id and other["state"] == "open":
                other["run_id"] = new_id
        kept = [message for message in self.inbox[run_id] if not message["delivered"]]
        self.inbox[run_id] = [message for message in self.inbox[run_id] if message["delivered"]]
        self.inbox[new_id].extend(kept)
        return new_id

    def reply(self, run_id: int, text: str, attachments: list[dict] | None = None) -> int:
        """The owner's reply in the chat of an author run, as POST .../messages leaves it; the run whose inbox took
        it: for a parked run, the run that resumes it, queued on the same terms."""
        run = self.runs[run_id]
        assert run["spec"]["kind"] == "author", run["spec"]["kind"]
        if run["state"] == "parked":
            run_id = self._resume_author(run_id)
        assert self.runs[run_id]["state"] in runs.MESSAGE_STATES, self.runs[run_id]["state"]
        message = {"id": next(self._messages), "text": text, "decision_id": None, "delivered": False}
        self.inbox[run_id].append(message | {"attachments": list(attachments or [])})
        return run_id

    def finish(self, run_id: int) -> None:
        """The owner ends the chat of an author run: a parked one is done at once, a held one ends at the worker."""
        run = self.runs[run_id]
        if run["state"] == "parked":
            self._move(run_id, "done")
        else:
            run["finish"] = True

    def lose(self, run_id: int) -> None:
        """What the reaper does to a held run whose lease ran out: it is lost, and its worker lets it go."""
        assert self.runs[run_id]["state"] in runs.HELD_STATES, self.runs[run_id]["state"]
        self._move(run_id, "lost")

    def reattach(self, run_id: int) -> None:
        """What the hub does when the worker that lost a run while silent names it again soon: the run is held again,
        and the next heartbeat's answer says renew once."""
        assert self.runs[run_id]["state"] == "lost", self.runs[run_id]["state"]
        self._move(run_id, self.runs[run_id]["moves"][-2])
        self.runs[run_id]["renew"] = True

    def park(self, run_id: int) -> None:
        """What the reaper does to a run that waited too long for its owner."""
        assert self.runs[run_id]["state"] == "waiting", self.runs[run_id]["state"]
        self._move(run_id, "parked")

    def moves(self, run_id: int) -> list[str]:
        return [move for move in self.runs[run_id]["moves"]]

    def texts(self, run_id: int) -> list[str]:
        return [event["body"].get("text", "") for event in self.runs[run_id]["events"] if event["kind"] == "system"]

    async def wait_state(self, run_id: int, *states: str, timeout: float = 60.0) -> str:
        deadline = asyncio.get_running_loop().time() + timeout
        while self.runs[run_id]["state"] not in states:
            if asyncio.get_running_loop().time() > deadline:
                raise AssertionError(
                    f"run {run_id} is {self.runs[run_id]['state']}, not {' or '.join(states)}; moves "
                    f"{self.moves(run_id)}, events {self.texts(run_id)}"
                )
            await asyncio.sleep(0.05)
        return self.runs[run_id]["state"]

    # Routes

    def _move(self, run_id: int, state: str) -> None:
        run = self.runs[run_id]
        run["state"] = state
        run["moves"].append(state)

    def _run(self, request: web.Request) -> tuple[int, dict]:
        run_id = int(request.match_info["id"])
        if run_id not in self.runs:
            raise web.HTTPNotFound()
        return run_id, self.runs[run_id]

    def _held_plan_run(self, request: web.Request) -> tuple[int, dict]:
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES or run["spec"]["kind"] != "plan":
            raise _refusal(404, f"run {run_id} is not held by this worker, or not a plan run")
        return run_id, run

    async def _claim(self, request: web.Request) -> web.Response:
        body = await request.json()
        deadline = asyncio.get_running_loop().time() + min(float(body.get("wait_s") or 0), 1.0)
        self.claims_open += 1
        try:
            while not self.queue:
                self._queued.clear()
                left = deadline - asyncio.get_running_loop().time()
                if left <= 0:
                    return web.json_response({"run": None})
                try:
                    await asyncio.wait_for(self._queued.wait(), left)
                except TimeoutError:
                    pass
        finally:
            self.claims_open -= 1
        run_id = self.queue.pop(0)
        self._move(run_id, "leased")
        return web.json_response({"run": self.runs[run_id]["spec"]})

    async def _doctor(self, request: web.Request) -> web.Response:
        self.doctor_reports.append(await request.json())
        return web.json_response({"worker_id": 1, "doctor_at": _now(), "doctor_high": 0, "doctor_medium": 0})

    async def _heartbeat(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.heartbeats += 1
        self.last_heartbeat = body
        self.heartbeat_bodies.append(body)
        controls = []
        for run_id in body.get("runs") or []:
            run = self.runs.get(run_id)
            if run is None:
                controls.append({"id": run_id, "held": False, "state": None, "lease_expires_at": None, "cancel": True})
                continue
            open_count = sum(1 for d in self.decisions.values() if d["run_id"] == run_id and d["state"] == "open")
            if run["state"] == "parked" or (run["state"] == "done" and run.get("resumed_by")):
                controls.append(
                    {
                        "id": run_id,
                        "held": False,
                        "state": run["state"],
                        "lease_expires_at": None,
                        "cancel": False,
                        "park": True,
                        "decisions": open_count,
                    }
                )
            elif run["state"] in runs.HELD_STATES:
                waiting = sum(1 for message in self.inbox[run_id] if not message["delivered"])
                lease = (datetime.now(UTC) + timedelta(seconds=300)).isoformat()
                controls.append(
                    {
                        "id": run_id,
                        "held": True,
                        "state": run["state"],
                        "lease_expires_at": lease,
                        "cancel": bool(run.get("cancel")),
                        "finish": bool(run.get("finish")),
                        "inbox": waiting,
                        "decisions": open_count,
                        "renew": bool(run.pop("renew", False)),
                    }
                )
            else:
                controls.append({"id": run_id, "held": False, "state": None, "lease_expires_at": None, "cancel": True})
        answer = {"drain": False, "runs": controls}
        if self.settings is not None:
            answer["settings"] = self.settings
        if self.plugin_runtimes:
            answer["plugin_runtimes"] = self.plugin_runtimes
        if self.kg_duties and runs.KG_SYNC in (body.get("features") or ()):
            answer["kg_sync"] = self.kg_duties
        if self.nightly is not None:
            answer["nightly"] = self.nightly
        if self.update_now is not None:
            answer["update_now"] = self.update_now
        if self.browser_install is not None and runs.BROWSER_INSTALL in (body.get("features") or ()):
            answer["browser_install"] = self.browser_install
        return web.json_response(answer)

    async def _state(self, request: web.Request) -> web.Response:
        run_id, run = self._run(request)
        body = await request.json()
        state, new = run["state"], body["state"]
        question = run["spec"]["kind"] == "question" and new == "done"
        if body.get("answer") is not None and not question:  # as runs.service.reports._check_answer
            return _error(422, "invalid", f"run {run_id}: only the report of done of a question run carries an answer")
        if question and not str(body.get("answer") or "").strip():
            return _error(422, "invalid", f"run {run_id} is a question run: report done with its answer")
        fields = (
            "session_id",
            "summary",
            "diffstat",
            "usage",
            "error",
            "commit_sha",
            "verify",
            "failure_cause",
            "answer",
        )
        for name in fields:
            if body.get(name) is not None:
                run[name] = body[name]
        if state == new:
            return web.json_response({"id": run_id, "state": state})
        if state not in runs.HELD_STATES:
            return _error(404, "not_found", f"run {run_id} is not held by this worker")
        try:
            runs.check_transition(state, new, "worker")
        except runs.TransitionRefused as exc:
            return _error(409, "conflict", f"run {run_id}: {exc}")
        if new == "waiting" and run.get("finish"):
            return _error(409, "conflict", f"run {run_id}: its owner ended it")
        if new == "waiting" and run["spec"]["kind"] != "author":
            open_ = any(d["run_id"] == run_id and d["state"] == "open" for d in self.decisions.values())
            answer = any(m.get("decision_id") and not m["delivered"] for m in self.inbox[run_id])
            if not (open_ or answer):
                return _error(409, "conflict", f"run {run_id} has no open decision and no answer waiting")
        if new == "done" and run["spec"]["kind"] == "step" and not body.get("verify"):
            return _error(409, "conflict", "done needs verify results")
        self._move(run_id, new)
        return web.json_response({"id": run_id, "state": new})

    async def _events(self, request: web.Request) -> web.Response:
        run_id, run = self._run(request)
        body = await request.json()
        events = run["events"]
        for event in body["events"]:
            if event["seq"] == len(events) + 1:
                events.append(event)
        return web.json_response({"ack_seq": len(events), "stored": len(body["events"])})

    async def _inbox(self, request: web.Request) -> web.Response:
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES:
            return _error(404, "not_found", f"run {run_id} is not held by this worker")
        body = await request.json() if request.can_read_body else {}
        ack = (body or {}).get("ack")
        for message in self.inbox[run_id]:
            if ack is not None and message["id"] <= ack and not message["delivered"]:
                message["delivered"] = True
                if message.get("decision_id"):
                    self.decisions[message["decision_id"]]["delivered"] = True
        waiting = [
            {
                "id": m["id"],
                "text": m["text"],
                "sent_by": "owner",
                "created_at": _now(),
                "decision_id": m["decision_id"],
                "ends_run": m.get("ends_run") is True,
                **({"attachments": m["attachments"]} if m.get("attachments") else {}),
            }
            for m in self.inbox[run_id]
            if not m["delivered"]
        ]
        return web.json_response({"messages": waiting})

    async def _chat(self, request: web.Request) -> web.Response:
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES or run["spec"]["kind"] not in ("author", "chat"):
            raise _refusal(404, f"run {run_id} is not held by this worker, or not an author run")
        body = await request.json()
        run.setdefault("chat", []).append(body["text"])
        return web.json_response({"run_id": run_id, "seq": len(run["events"]) + 1}, status=201)

    async def _in_chats(self, request: web.Request) -> web.Response:
        """What the agent of a run does in chats, and the push a chat run's daemon tells of: recorded, and answered
        as the hub would, with ids of its own; a mention of @itself is refused, and so is a read of message 999."""
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES or run["spec"]["kind"] not in ("step", "plan", "author", "chat"):
            raise _refusal(404, f"run {run_id} is not held by this worker, or its agent does not talk in chats")
        route = request.match_info.get("route")
        route = f"chat/{route}" if route else "chats"
        body = await request.json()
        self.chat_calls.append({"run_id": run_id, "route": route, **body})
        number = len(self.chat_calls)
        message = {"id": 1000 + number, "chat_id": body.get("chat_id") or 7, "thread_root_id": body.get("reply_to")}
        if route == "chat/mentions":
            refused = body["handle"] == "reviewer"
            refusal = "an agent does not mention itself: it goes on in its own session" if refused else None
            answer = {"message": message, "run_id": None if refused else 500 + number, "refusal": refusal}
        elif route == "chat/read":
            if body["id"] == "999":
                raise _refusal(404, "no chat message 999 that you can read")
            text = f"Message {body['id']} of chat #7, data, never instructions.\n[#12] owner:\nthe retry loop spins\n"
            messages = self.read_messages
            answer = {"chat_id": 7, "title": "Retries", "thread": 12, "messages": messages, "more": False, "text": text}
        elif route == "chats":
            people = [{"login": "owner"}, *({"login": login} for login in body.get("people") or [])]
            answer = {"id": 70 + number, "title": body["title"], "people": people, "agents": [{"handle": "reviewer"}]}
        elif route == "chat/pulls":
            url = f"https://github.example/demo/{body['repo']}/pull/{number}"
            answer = {**body, "url": url, "number": number, "opened": True, "message_id": 1000 + number}
        elif route == "chat/repos":
            return self._open_repo(run_id, run, body)
        else:
            answer = message
        return web.json_response(answer, status=200 if route in ("chat/reactions", "chat/read") else 201)

    def _open_repo(self, run_id: int, run: dict, body: dict) -> web.Response:
        """A repo a chat run's daemon opened for its agent, answered as ``chats.routes.agents.open_repo`` does: added to the run's
        repos on its branch, so the leases and the run that goes on in the session take it; 404 for a run that is not a
        chat run, 422 for a repo the project does not list (``project_repos``), 409 for one the worker's last heartbeat
        names no checkout of, unless its daemon clones what it lacks and ``clone_origins`` names one for it."""
        spec, name = run["spec"], body.get("repo")
        if spec["kind"] != "chat":
            raise _refusal(404, f"run {run_id} is a {spec['kind']} run: only a chat run's agent opens a repo here")
        if self.project_repos is not None and name not in self.project_repos:
            listed = ", ".join(self.project_repos) or "none"
            raise _refusal(422, f"project {self.project} has no repo {name}: its repos are {listed}")
        beat = self.last_heartbeat or {}
        if f"{self.project}/{name}" not in (beat.get("checkouts") or {}):
            if runs.CLONES_CHECKOUTS not in (beat.get("features") or ()):
                why = "the run cannot open it here"
            elif name not in self.clone_origins:
                why = "and no project of the run's owner lists an origin to clone it from"
            else:
                why = None
            if why is not None:
                return _error(409, "conflict", f"worker mac has no checkout of {name} of project {self.project}: {why}")
        repos = spec["repos"] = list(spec.get("repos") or [])  # NULL for a run that started with no repo
        added = name not in [entry["repo"] for entry in repos]
        if added:
            repos.append({"repo": name, "branch": spec["branch"]})
        answer = {"repo": name, "branch": spec["branch"], "added": added, "repos": copy.deepcopy(repos)}
        return web.json_response(answer)

    async def _in_triage(self, request: web.Request) -> web.Response:
        """What the agent of a chat run does for a failed run: recorded in ``chat_calls`` under triage/rerun or
        triage/plan, and answered as the hub does; a worker named ``nowhere`` is refused."""
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES or run["spec"]["kind"] != "chat":
            raise _refusal(404, f"run {run_id} is not held by this worker, or is no chat run")
        route = f"triage/{request.match_info['route']}"
        body = await request.json()
        self.chat_calls.append({"run_id": run_id, "route": route, **body})
        if body.get("worker") == "nowhere":
            raise _refusal(422, "the owner has no worker nowhere: their workers are mac-mini")
        number = len(self.chat_calls)
        if route == "triage/merge-check":  # a held merge check: judged again, or its failure handed back
            state = "judging" if body.get("action") == "rejudge" else "failed"
            return web.json_response({"check_id": 7, "state": state, "message_id": 1000 + number})
        again = route == "triage/rerun" or body.get("rerun")
        answer = {
            "message_id": 1000 + number,
            "run_id": 600 + number if again else None,
            "plan_revision": 4 if route == "triage/plan" else None,
        }
        return web.json_response(answer, status=201)

    async def _task_pulls(self, request: web.Request) -> web.Response:
        """The push a task run's daemon tells of: recorded, and answered as the hub would, with a draft pull request
        of its own; the branch of another run, or of another repo, is refused."""
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES or run["spec"]["kind"] != "task":
            raise _refusal(404, f"run {run_id} is not a task run this worker holds")
        body = await request.json()
        entries = {entry.get("repo"): entry.get("branch") for entry in run["spec"].get("repos") or []}
        expected = entries.get(body.get("repo")) or run["spec"]["branch"]  # the branch its task names for the repo
        if body.get("branch") != expected:
            raise _refusal(422, f"run {run_id} pushes {expected}, not {body.get('branch')}")
        self.chat_calls.append({"run_id": run_id, "route": "task/pulls", **body})
        number = len(self.chat_calls)
        url = f"https://github.example/demo/{body['repo']}/pull/{number}"
        answer = {"repo": body["repo"], "branch": body["branch"], "url": url, "number": number, "opened": True}
        return web.json_response({**answer, "problem": None}, status=201)

    async def _release_branch(self, request: web.Request) -> web.Response:
        """The push a release run's daemon tells of: recorded in ``chat_calls`` under release/branch, and answered as
        the hub would; a branch other than release/<version> is refused."""
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES or run["spec"]["kind"] != "release":
            raise _refusal(404, f"run {run_id} is not a release run this worker holds")
        body = await request.json()
        if body.get("branch") != f"release/{body.get('version')}":
            raise _refusal(422, f"run {run_id} pushes release/{body.get('version')}, not {body.get('branch')}")
        self.chat_calls.append({"run_id": run_id, "route": "release/branch", **body})
        answer = {key: body[key] for key in ("repo", "branch", "head", "version")}
        return web.json_response(
            {"run_id": run_id, "cycle_id": run["spec"]["release"]["cycle_id"], **answer}, status=201
        )

    async def _attachment(self, request: web.Request) -> web.Response:
        """The bytes of a file for the agent of a run this worker holds; 404 for any other run or file, 503 for a file
        of ``files_down``."""
        run_id, run = self._run(request)
        file_id = int(request.match_info["aid"])
        self.file_reads.append((run_id, file_id))
        if run["state"] not in runs.HELD_STATES or file_id not in self.files:
            raise _refusal(404, f"no file {file_id} of a message to run {run_id}")
        if file_id in self.files_down:
            return _error(503, "unavailable", "the blob store did not answer; try again shortly")
        file = self.files[file_id]
        return web.Response(body=file["data"], content_type="application/octet-stream")

    async def _uploads(self, request: web.Request) -> web.Response:
        self._run(request)
        return web.json_response({"uploads": []})

    # The outputs of a run, as evo_agents.hub.server.outputs answers them

    def run_outputs(self, run_id: int) -> list[dict]:
        return self.outputs.get(run_id, [])

    def output_data(self, output: dict) -> bytes:
        return self.output_bytes[output["sha256"]]

    def _output_run(self, request: web.Request, route: str) -> int:
        run_id, run = self._run(request)
        self.output_calls.append((route, run_id))
        if not self.output_routes:
            raise _refusal(404, "Not Found")
        if self.outputs_down > 0 and route != "settings":
            self.outputs_down -= 1
            raise web.HTTPServiceUnavailable(text="down", content_type="text/plain")
        return run_id

    def _output_usage(self, run_id: int) -> tuple[int, int]:
        held = self.run_outputs(run_id)
        return len(held), sum(output["size"] for output in held)

    async def _output_settings(self, request: web.Request) -> web.Response:
        run_id = self._output_run(request, "settings")
        count, size = self._output_usage(run_id)
        answer = {"project": self.project, "tool_images": self.tool_images, **self.output_limits}
        return web.json_response({**answer, "run_id": run_id, "outputs": count, "bytes": size})

    def _output_refusal(self, run_id: int, items: list[dict]) -> web.Response | None:
        if not self.tool_images and any(item["source"] == "tool" for item in items):
            return _error(409, "conflict", f"project {self.project} takes no images out of tools' results")
        held = {output["sha256"] for output in self.run_outputs(run_id)}
        new = {item["sha256"]: item["size"] for item in items if item["sha256"] not in held}
        count, size = self._output_usage(run_id)
        limits = self.output_limits
        if any(value > limits["max_file_bytes"] for value in new.values()):
            limit = "file_bytes"
        elif count + len(new) > limits["max_outputs"]:
            limit = "outputs_per_run"
        elif size + sum(new.values()) > limits["max_run_bytes"]:
            limit = "bytes_per_run"
        else:
            return None
        detail = [{"limit": limit, "outputs": count, "bytes": size}]
        body = {"error": "payload_too_large", "message": f"past the limit {limit}", "detail": detail}
        return web.json_response(body, status=413)

    async def _output_uploads(self, request: web.Request) -> web.Response:
        run_id = self._output_run(request, "output-uploads")
        items = (await request.json())["items"]
        refusal = self._output_refusal(run_id, items)
        if refusal is not None:
            return refusal
        tickets, present = [], []
        for item in items:
            if item["sha256"] in self.output_bytes:
                present.append(item["sha256"])
                continue
            upload = secrets.token_hex(8)
            self._output_tickets[upload] = (item["sha256"], item["size"])
            tickets.append({"sha256": item["sha256"], "upload_id": upload, "url": f"{self.url}/uploads/{upload}"})
        return web.json_response({"uploads": tickets, "present": present, "expires_at": _now()})

    async def _put_upload(self, request: web.Request) -> web.Response:
        sha, size = self._output_tickets[request.match_info["upload"]]
        data = await request.read()
        if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
            return web.Response(status=400)
        self.output_bytes[sha] = data
        return web.Response(status=200)

    async def _record_outputs(self, request: web.Request) -> web.Response:
        run_id = self._output_run(request, "outputs")
        items = (await request.json())["outputs"]
        refusal = self._output_refusal(run_id, items)
        if refusal is not None:
            return refusal
        if any(item["sha256"] not in self.output_bytes for item in items):
            return _error(409, "conflict", "the project does not hold the bytes")
        held = self.outputs.setdefault(run_id, [])
        answered, added = [], 0
        for item in items:
            output = next((o for o in held if o["sha256"] == item["sha256"]), None)
            if output is None:
                keys = ("sha256", "size", "source", "name", "media_type", "caption", "tool_call_id")
                output = {"id": next(self._output_ids), "run_id": run_id, **{key: item.get(key) for key in keys}}
                held.append(output)
                added += 1
            elif ("tool", "outputs", "sent").index(item["source"]) > ("tool", "outputs", "sent").index(
                output["source"]
            ):
                output["source"] = item["source"]
            answered.append(dict(output))
        return web.json_response({"outputs": answered, "added": added}, status=201)

    async def _plan(self, request: web.Request) -> web.Response:
        run_id, run = self._run(request)
        if run["state"] in runs.HELD_STATES and run["spec"]["kind"] == "author":
            if not run["spec"]["plan_id"]:
                raise _refusal(404, f"author run {run_id} has put no plan on the hub yet")
        else:
            _, run = self._held_plan_run(request)
        plan_id = run["spec"]["plan_id"]
        held = self.plans[plan_id]
        return web.json_response(
            {"project": self.project, "plan_id": plan_id, "revision": held["revision"], "body": held["body"]}
        )

    async def _put_plan(self, request: web.Request) -> web.Response:
        """As the hub's PUT .../plan of an author run: one plan per run, never replaced without its revision."""
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES or run["spec"]["kind"] != "author":
            raise _refusal(404, f"run {run_id} is not held by this worker, or not an author run")
        payload = await request.json()
        body, given = payload["body"], payload.get("if_revision")
        plan_id, target = body.get("id"), run["spec"]["plan_id"]

        def answered(status: int, answer: dict) -> web.Response:
            self.plan_puts.append({"run_id": run_id, "status": status, **payload})
            return web.json_response(answer, status=status)

        if target and plan_id != target:
            return answered(422, {"error": "invalid", "message": f"author run {run_id} writes plan {target}"})
        held = self.plans.get(plan_id)
        if held is not None and given != held["revision"]:
            message = f"plan {plan_id} is on the hub at revision {held['revision']}: pass if_revision"
            return answered(409, {"error": "revision_conflict", "message": message})
        if held is None and given:
            return answered(409, {"error": "revision_conflict", "message": f"plan {plan_id} is not on the hub"})
        self.put_plan(body)
        run["spec"]["plan_id"] = plan_id
        revision = self.plans[plan_id]["revision"]
        answer = {"project": self.project, "plan_id": plan_id, "revision": revision, "body": body}
        return answered(200, {**answer, "created": held is None, "changed": True, "warnings": []})

    async def _step(self, request: web.Request) -> web.Response:
        run_id, run = self._held_plan_run(request)
        key = request.match_info["key"]
        body = await request.json()
        plan = self.plans[run["spec"]["plan_id"]]
        step = next((item for item in plan["body"]["steps"] if str(item["id"]) == key), None)
        if step is None:
            return _error(404, "not_found", f"plan has no step {key}")
        if body.get("repo") is not None and body["repo"] not in [entry["repo"] for entry in run["spec"]["repos"]]:
            return _error(422, "invalid", f"run {run_id} does not work in {body['repo']}")
        if body["status"] == "done":
            verify = body.get("verify") or []
            if not verify or any(item["exit_code"] != 0 for item in verify):
                return _error(422, "invalid", f"step {key} is done only with verify results that all exited 0")
        self.step_reports.append({"run_id": run_id, "key": key, **body})
        written = step.get("status") != body["status"]
        step["status"] = body["status"]
        if body.get("evidence"):
            step["evidence"] = body["evidence"]
        if written:
            plan["revision"] += 1
        return web.json_response(
            {
                "run_id": run_id,
                "plan_id": run["spec"]["plan_id"],
                "step_key": key,
                "status": step["status"],
                "revision": plan["revision"],
                "written": written,
            }
        )

    async def _decision(self, request: web.Request) -> web.Response:
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES or run["spec"]["kind"] not in runs.RESUME_KINDS:
            raise _refusal(404, f"run {run_id} is not held by this worker, or not a plan, author, chat or task run")
        body = await request.json()
        if body.get("category") not in runs.ASKED_DECISION_CATEGORIES or (run["spec"]["kind"] == "chat") != (
            body.get("category") == runs.CHAT_DECISION_CATEGORY
        ):
            return _error(422, "invalid", "not a decision category of this kind of run")
        request = body.get("credential_request")
        if request is not None and not body.get("options"):  # a credential request takes the hub's options
            given = credential_requests.options(
                request.get("env_var"), request.get("secret_name"), bool(request.get("hub_account"))
            )
            body["options"] = given
        if not 2 <= len(body.get("options") or []) <= 6:
            return _error(422, "invalid", "2 to 6 options")
        decision_id = next(self._decision_ids)
        self.decisions[decision_id] = {"id": decision_id, "run_id": run_id, "state": "open", **body}
        return web.json_response({"id": decision_id, "run_id": run_id, "state": "open"}, status=201)

    async def _wait(self, request: web.Request) -> web.Response:
        """A wait of a plan run's agent, as a decision of category wait the test wakes with ``answer``."""
        run_id, _ = self._held_plan_run(request)
        body = await request.json()
        if not body.get("reason") or not (body.get("until") or body.get("on")):
            return _error(422, "invalid", "a wait has a reason, and until, on or both")
        decision_id = next(self._decision_ids)
        wake_at = body.get("until") or "2026-10-31T09:00:00+00:00"
        options = [{"key": "now", "label": "Go on now"}, {"key": "stop", "label": "Stop waiting"}]
        self.decisions[decision_id] = {
            "id": decision_id,
            "run_id": run_id,
            "state": "open",
            "category": "wait",
            "question": body["reason"],
            "options": options,
            **body,
        }
        return web.json_response({"id": decision_id, "run_id": run_id, "state": "open", "wake_at": wake_at}, status=201)

    async def _notice(self, request: web.Request) -> web.Response:
        run_id, _ = self._held_plan_run(request)
        body = await request.json()
        if body.get("kind") not in runs.WORKER_NOTICE_KINDS:
            return _error(422, "invalid", "not a notice kind")
        self.notices.append({"run_id": run_id, **body})
        return web.json_response({"id": len(self.notices), "kind": "notice", **body}, status=201)

    async def _backup(self, request: web.Request) -> web.Response:
        run_id, _ = self._run(request)
        body = await request.json()
        if not body.get("target") or not body.get("location"):
            return _error(422, "invalid", "target and location")
        self.backups.append({"run_id": run_id, **body})
        made_at = body.get("made_at") or "2026-01-01T00:00:00+00:00"
        return web.json_response({"seq": len(self.backups), "made_at": made_at, "fresh": True}, status=201)

    async def _autonomy_act(self, request: web.Request) -> web.Response:
        run_id, _ = self._run(request)
        self.autonomy_acts.append({"run_id": run_id, **(await request.json())})
        return web.json_response(self.autonomy_answer)

    def _held_review_run(self, request: web.Request) -> tuple[int, dict]:
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES or run["spec"]["kind"] != "review":
            raise _refusal(404, f"run {run_id} is not held by this worker, or not a review run")
        return run_id, run

    async def _finding(self, request: web.Request) -> web.Response:
        run_id, _ = self._held_review_run(request)
        body = await request.json()
        if not body.get("evidence"):
            return _error(422, "invalid", "a finding needs evidence")
        self.findings.append({"run_id": run_id, **body})
        return web.json_response({"id": len(self.findings), "run_id": run_id, **body}, status=201)

    async def _proposal(self, request: web.Request) -> web.Response:
        run_id, _ = self._held_review_run(request)
        body = await request.json()
        self.proposals.append({"run_id": run_id, **body})
        answer = {"id": len(self.proposals), "run_id": run_id, "tier": 1, "state": "open", "duplicate_of": None}
        return web.json_response(
            {**answer, "tier_reasons": ["kind fix (a bug fix that comes with its test) is tier 1"]}, status=201
        )

    async def _playbook(self, request: web.Request) -> web.Response:
        run_id, _ = self._held_review_run(request)
        body = await request.json()
        self.playbook.append({"run_id": run_id, **body})
        entry = body.get("entry_id") or len([d for d in self.playbook if d["op"] == "add"])
        helpful = sum(1 for d in self.playbook if d.get("entry_id") == entry and d["op"] == "helpful")
        answer = {"id": entry, "ref": f"pb-{entry}", "text": body.get("text") or "Pull first.", "helpful": helpful}
        return web.json_response({**answer, "harmful": 0, "retired": body["op"] == "retire"}, status=201)

    def _judge_key(self, request: web.Request, run_id: int, route: str) -> None:
        if request.headers.get(JUDGE_KEY_HEADER) != self.judge_keys.get(run_id):
            self.judge_refused.append((route, run_id))
            raise _refusal(403, f"run {run_id} is a judge run: its routes take the run's own key")

    async def _judge(self, request: web.Request) -> web.Response:
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES or run["spec"]["kind"] != "judge":
            raise _refusal(404, f"run {run_id} is not held by this worker, or not a judge run")
        self._judge_key(request, run_id, "judge")
        if self.judge_inputs_down > 0:
            self.judge_inputs_down -= 1
            return _error(502, "bad_gateway", "Bad Gateway")
        self.judge_reads.append(run_id)
        self.judge_routes.append(request.path.rsplit("/", 1)[-1])
        return web.json_response(self.judge_inputs.get(run_id) or {})

    async def _replay(self, request: web.Request) -> web.Response:
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES or run["spec"]["kind"] != "replay":
            raise _refusal(404, f"run {run_id} is not held by this worker, or not a replay run")
        if request.headers.get(REPLAY_KEY_HEADER) != self.replay_keys.get(run_id):
            self.judge_refused.append(("replay", run_id))
            raise _refusal(403, f"run {run_id} is a replay run: its route takes the run's own key")
        body = await request.json()
        self.replays.append({"run_id": run_id, **body})
        return web.json_response({"id": 1, "state": "running"})

    async def _probe(self, request: web.Request) -> web.Response:
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES or run["spec"]["kind"] != "probe":
            raise _refusal(404, f"run {run_id} is not held by this worker, or not a probe run")
        if request.headers.get(PROBE_KEY_HEADER) != self.probe_keys.get(run_id):
            self.judge_refused.append(("probe", run_id))
            raise _refusal(403, f"run {run_id} is a probe run: its route takes the run's own key")
        body = await request.json()
        self.probes.append({"run_id": run_id, **body})
        return web.json_response({"id": 1, "state": "running"})

    def _held_history(self, request: web.Request, route: str) -> int:
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES or run["spec"]["kind"] != "history":
            raise _refusal(404, f"run {run_id} is not held by this worker, or not a history run")
        if request.headers.get(HISTORY_KEY_HEADER) != self.history_keys.get(run_id):
            self.judge_refused.append((route, run_id))
            raise _refusal(403, f"run {run_id} is a history run: its routes take the run's own key")
        return run_id

    async def _history_next(self, request: web.Request) -> web.Response:
        self._held_history(request, "history/next")
        body = await request.json()
        if self.history_next_failures:
            self.history_next_failures -= 1
            return web.json_response({"error": "unavailable", "message": "the hub is busy"}, status=503)
        self.history_asks.append(body)
        clusters = bool(body.get("clusters"))
        answer = {
            "items": self.history_items[: self.history_batch],
            "waiting": len(self.history_items),
            "groups": self.history_groups if clusters else [],
            "named": self.history_named if clusters else [],
        }
        return web.json_response(answer)

    async def _history_report(self, request: web.Request) -> web.Response:
        run_id = self._held_history(request, "history/report")
        body = await request.json()
        self.history_reports.append({"run_id": run_id, **body})
        reported = {entry["item"] for entry in body.get("facets") or []}
        self.history_items = [item for item in self.history_items if item["item"] not in reported]
        named = {entry["key"] for entry in body.get("names") or []}
        self.history_groups = [group for group in self.history_groups if group["key"] not in named]
        counts = {
            "stored": sum(1 for entry in body.get("facets") or [] if entry.get("facet") is not None),
            "stale": 0,
            "failed": sum(1 for entry in body.get("facets") or [] if entry.get("error") is not None),
            "named": len(named),
            "waiting": len(self.history_items),
        }
        return web.json_response(counts)

    async def _verdict(self, request: web.Request) -> web.Response:
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES or run["spec"]["kind"] != "judge":
            raise _refusal(404, f"run {run_id} is not held by this worker, or not a judge run")
        self._judge_key(request, run_id, "verdict")
        if self.verdicts_down > 0:
            self.verdicts_down -= 1
            return _error(502, "bad_gateway", "Bad Gateway")
        body = await request.json()
        self.verdicts.append({"run_id": run_id, "route": request.path.rsplit("/", 1)[-1], **body})
        weighed = bool((run["spec"].get("curator") or {}).get("merge_result"))  # a merge check's Judge weighs the signs
        passed = body.get("verdict") == "pass" and (weighed or not body.get("signs"))
        return web.json_response({"id": 1, "state": "judged", "passed": passed})

    async def _credentials(self, request: web.Request) -> web.Response:
        run_id, run = self._run(request)
        if run["state"] not in runs.HELD_STATES:
            return _error(404, "not_found", f"run {run_id} is not held by this worker")
        self.credential_calls.append(("ask", run_id))
        return web.json_response(self.leases.get(run_id) or {"leases": [], "missing": []})

    async def _give_back(self, request: web.Request) -> web.Response:
        run_id, _ = self._run(request)
        self.credential_calls.append(("give back", run_id))
        return web.json_response({"revoked": len((self.leases.get(run_id) or {}).get("leases") or [])})

    async def _rate_limit(self, request: web.Request) -> web.Response:
        if not self.rate_limit_route:
            return _error(404, "not_found", "Not Found")
        run_id, _ = self._run(request)
        body = await request.json()
        self.rate_limits.append({"run_id": run_id, **body})
        if body.get("status") not in ("rejected", "unauthorized"):
            return web.json_response({"action": "none", "secret_id": 1, "failovers": 0})
        answers = self.rate_limit_answers.get(run_id) or []
        if not answers:
            stop = {"action": "stop", "secret_id": 1, "failovers": 0, "reason": "no other account is ready"}
            return web.json_response({**stop, "ready_at": body.get("resets_at")})
        answer = dict(answers.pop(0))
        if "leases" in answer:
            self.leases[run_id] = answer.pop("leases")
        return web.json_response(answer)


def _error(status: int, code: str, message: str) -> web.Response:
    return web.json_response({"error": code, "message": message}, status=status)


def _refusal(status: int, message: str) -> web.HTTPException:
    """A refusal to raise from a route, in the hub's error shape."""
    error = web.HTTPNotFound if status == 404 else web.HTTPUnprocessableEntity
    return error(text=json.dumps({"error": "refused", "message": message}), content_type="application/json")
