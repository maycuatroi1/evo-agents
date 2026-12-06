"""A probe run (kind ``probe``): one probe of a Curator's change, k agent sessions with its rule on and k
with it off.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from evo_agents.hub.curator import core as curator
from evo_agents.hub.curator import probes, replay
from evo_agents.infra.text import shorten
from evo_agents.worker import gitops, untrusted
from evo_agents.worker.checkouts import default_branch_of
from evo_agents.worker.hubapi import HubProblem
from evo_agents.worker.runner import access, verify
from evo_agents.worker.runner import replay_files as files
from evo_agents.worker.runner import traits as run_kinds
from evo_agents.worker.runner.common import RunFailed
from evo_agents.worker.runner.conversation import Conversation
from evo_agents.worker.runner.directory import RunDirectory
from evo_agents.worker.runner.replay import HARNESS_COMMIT, SKILLS, ArmFigures, Refused, ReplayRun, usage_cost

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

TRACES = "traces"
SCRATCH = "scratch"


class SessionFigures(ArmFigures):
    def __init__(self):
        super().__init__()
        self.commands: list[str] = []
        self.model: str | None = None

    def __call__(self, kind: str, body: dict) -> None:
        super().__call__(kind, body)
        if kind == "tool_call" and body.get("kind") == "execute":
            command = (body.get("rawInput") or {}).get("command")
            if isinstance(command, str) and len(self.commands) < probes.MAX_COMMANDS:
                self.commands.append(command[: probes.MAX_COMMAND_CHARS])
        elif kind == "output" and isinstance(body.get("raw"), dict):
            model = body["raw"].get("model")
            if isinstance(model, str) and model and self.model is None:
                self.model = model[:200]


class ProbeRun(ReplayRun):
    traits = run_kinds.KINDS["probe"]

    def __init__(self, run: Run):
        self.run = run
        self.change = run.curator or {}
        self.probe = self.change.get("probe") or {}
        probe = self.probe
        self.task = {"repo": probe.get("repo"), "verify": [probe["verify"]] if probe.get("verify") else []}
        run.title = run.spec.get("title") or (
            f"probe #{probe.get('probe_id')} of "
            + (f"rule {probe.get('ref')}" if probe.get("arms") else f"change #{self.change.get('change_id')}")
        )
        self.directory = RunDirectory(run)
        self.conversation = Conversation(run, self.directory, after_turn=self.no_more)
        self.total = curator.budget_of(run.spec) or {}
        self.env = gitops.without_hooks(run.daemon.env)
        self.usages: list = []
        self.k = max(1, min(int(probe.get("k") or probes.DEFAULT_K), probes.MAX_K))
        arms = probe.get("arms")
        self.arms = arms if isinstance(arms, dict) else None

    @property
    def what(self) -> str:
        if self.arms is not None:
            return f"plugin {self.probe.get('plugin') or 'removed'} rule {self.probe.get('ref')}"
        return f"the Curator's change #{self.change.get('change_id')}"

    @property
    def harness_repo(self) -> str | None:
        return (self.change.get("probe") or {}).get("change_repo")

    async def steps(self) -> None:
        run, probe = self.run, self.probe
        names = access.repo_names([probe.get("repo"), self.harness_repo])
        run.note(
            f"Run #{run.id} claimed by worker {run.daemon.config.name}: probe #{probe.get('probe_id')} of {self.what}, "
            f"{self.k} session(s) with its rule on and {self.k} with it off, "
            f"{run.runtime}, timeout {run.timeout_s // 60} min of agent time. Nothing is committed to origin or pushed."
        )
        cls = run.agent.runtime_class()
        if not probe.get("repo") or not probe.get("verify") or not self.harness_repo:
            raise RunFailed("the claim of a probe run names no probe, or no change")
        await access.take_credentials(run, names)
        run.check()
        path = untrusted.scrubbed_env(run.daemon.env).get("PATH")
        await access.check(run, names, path=path, verify=[probe["verify"]])
        run.check()
        try:
            plan = await self.prepare()
        except Refused as exc:
            await self.post({"stale": shorten(exc.reason, probes.MAX_REASON_CHARS)})
            await self.end(f"Nothing probed: the probe is stale this week, {exc.reason}.")
            return
        passed = dict.fromkeys(probes.ARMS, 0)
        for index in range(1, self.k + 1):
            for arm in probes.ARMS:
                run.check()
                session = await self.session(cls, arm, index, plan)
                passed[arm] += session["passed"]
                found = {"base_sha": plan["base"], "harness_sha": plan["refs"]["on"], "session": session}
                await self.post(found | ({"arms_at": plan["arms_at"]} if plan.get("arms_at") else {}))
        words = ", ".join(f"arm {arm} passed {passed[arm]} of {self.k}" for arm in probes.ARMS)
        await self.end(f"Probed #{probe.get('probe_id')} on {run.runtime}: {words}.")

    async def read(self, source: Path, harness: Path) -> dict:
        run, change = self.run, self.change
        base = await self.base_of(source)
        if self.arms is not None:
            return self.read_rule(source, base)
        branch = change.get("base_branch") or await gitops.remote_default_branch(harness)
        branch = branch or default_branch_of(run.daemon.config, run.project, self.harness_repo) or "main"
        tip = await files.commit_of(harness, f"refs/remotes/origin/{branch}", self.env)
        if tip is None:
            raise Refused(f"origin of {self.harness_repo} has no {branch}")
        try:
            new, old = await self.diff_of(harness, tip)
        except Refused as exc:
            raise Refused(
                f"the arms are made neither at {branch} less the change's diff nor at the change's commits: {exc.reason}"
            ) from None
        paths = probes.placed_paths(await files.changed_between(harness, old, new, self.env), run.runtime)
        if not paths:
            raise Refused(f"the change places no harness file of {self.harness_repo} a probe on {run.runtime} places")
        try:
            off = await files.without_diff(harness, tip, old, new, paths, self.directory.path / SCRATCH, self.env)
            on, arms_at = tip, probes.ARMS_AT_TIP
            where = f"arm on at {tip[:12]} of {branch}, arm off at {off[:12]}, that tip less the change's diff"
        except gitops.GitError as exc:
            on, off, arms_at = new, old, probes.ARMS_AT_CHANGE
            where = (
                f"the change's diff no longer comes off {branch} at {tip[:12]} ({shorten(str(exc), 300)}), so arm on is at "
                f"{new[:12]}, the change's commit, and arm off at {old[:12]}, the commit before it"
            )
        skills = sorted({found for found in map(replay.skill_dir, paths) if found})
        claude = run.runtime == probes.CLAUDE_CODE
        whole = set(paths) | ({probes.SETTINGS_FILE} if claude else set())
        for ref in (on, off):
            for directory in (*skills, *([probes.HOOKS_DIR] if claude else [])):
                whole.update(await files.files_under(harness, ref, directory, self.env))
        run.note(
            f"Probe from {base[:12]}, with {len(paths)} file(s) of the change ({', '.join(paths[:5])}"
            f"{', ...' if len(paths) > 5 else ''}): {where}.",
            base_sha=base,
            arms_at=arms_at,
        )
        return {
            "base": base,
            "source": source,
            "harness": harness,
            "refs": {"on": on, "off": off},
            "arms_at": arms_at,
            "paths": paths,
            "whole": sorted(whole),
            "skills": skills,
        }

    def read_rule(self, source: Path, base: str) -> dict:
        run, arms = self.run, self.arms
        on, off = arms.get("on") or {}, arms.get("off") or {}
        paths = probes.placed_paths([*on, *off], run.runtime)
        if not paths:
            raise Refused(f"the plugin's arms place no file a probe on {run.runtime} places")
        skills = sorted({found for found in map(replay.skill_dir, paths) if found})
        run.note(
            f"Probe from {base[:12]}, with {len(paths)} file(s) the plugin renders ({', '.join(paths[:5])}"
            f"{', ...' if len(paths) > 5 else ''}): arm on with the rule {self.probe.get('ref')}, arm off without it.",
            base_sha=base,
        )
        texts = {arm: {path: found.get(path) for path in paths} for arm, found in (("on", on), ("off", off))}
        return {
            "base": base,
            "source": source,
            "harness": source,
            "refs": {"on": base, "off": base},
            "paths": paths,
            "whole": paths,
            "skills": skills,
            "arms": texts,
        }

    def lay_out_rule(self, arm: str, plan: dict, name: str) -> None:
        root = self.directory.path / name
        repository = root / gitops.folder_name(self.task["repo"])
        texts = plan["arms"][arm]
        files.write_texts(texts, repository, probes.HOOKS_DIR)
        for skill in plan["skills"]:
            short = skill.rsplit("/", 1)[-1]
            under = {
                f"{short}/{path[len(skill) + 1 :]}": text
                for path, text in texts.items()
                if path.startswith(skill + "/")
            }
            files.write_texts(under, root / SKILLS)
        if self.run.runtime == probes.CLAUDE_CODE:
            loaded = {
                path: text
                for path, text in texts.items()
                if path == probes.SETTINGS_FILE or path.startswith(probes.HOOKS_DIR + "/")
            }
            files.write_texts(loaded, root, probes.HOOKS_DIR)

    async def base_of(self, source: Path) -> str:
        run, probe = self.run, self.probe
        if probe.get("base_sha"):
            found = await files.commit_of(source, probe["base_sha"], self.env)
            if found is None:
                raise Refused(f"origin of {probe['repo']} has no commit {probe['base_sha'][:12]}, the probe's base")
            return found
        branch = await gitops.remote_default_branch(source)
        branch = branch or default_branch_of(run.daemon.config, run.project, probe["repo"]) or "main"
        made = probe.get("made_at")
        when = made.isoformat() if isinstance(made, datetime) else str(made or "")
        found = (
            await files.first_parent_before(source, f"refs/remotes/origin/{branch}", when, self.env) if when else None
        )
        if found is None:
            raise Refused(f"{branch} of {probe['repo']} has no commit before the probe was made ({when or 'unknown'})")
        return found

    async def diff_of(self, harness: Path, tip: str) -> tuple[str, str]:
        probe, change = self.probe, self.change
        merge = probe.get("merge_sha")
        if merge:
            new = await files.commit_of(harness, merge, self.env)
            old = await files.commit_of(harness, f"{merge}^1", self.env) if new else None
            if new is None or old is None:
                raise Refused(
                    f"origin of {self.harness_repo} has no merge commit {merge[:12]} of the change, or its parent"
                )
            return new, old
        head = await files.commit_of(harness, change["head_sha"], self.env) if change.get("head_sha") else None
        old = await files.merge_base(harness, tip, head, self.env) if head else None
        if head is None or old is None:
            raise Refused(f"origin of {self.harness_repo} has neither the change's merge commit nor its head")
        return head, old

    async def lay_out(self, arm: str, plan: dict, *, ref=None, name=None) -> tuple[Path, Path, str | None]:
        root, repository, harness_folder = await super().lay_out(arm, plan, ref=ref, name=name)
        if plan.get("arms") is not None:
            try:
                self.lay_out_rule(arm, plan, name or arm)
                await files.commit_all(repository, HARNESS_COMMIT, self.env)
            except (gitops.GitError, OSError) as exc:
                raise RunFailed(f"{name or arm}: the plugin's files were not placed: {exc}", cause="checkout") from None
            return root, repository, harness_folder
        if self.run.runtime == probes.CLAUDE_CODE:
            pairs = [
                (path, path)
                for path in plan["whole"]
                if path == probes.SETTINGS_FILE or path.startswith(probes.HOOKS_DIR + "/")
            ]
            try:
                await files.write_at(plan["harness"], ref or plan["refs"][arm], pairs, root, self.env)
            except (gitops.GitError, OSError) as exc:
                raise RunFailed(
                    f"{name or arm}: the settings and hooks were not placed: {exc}", cause="checkout"
                ) from None
        return root, repository, harness_folder

    async def session(self, cls, arm: str, index: int, plan: dict) -> dict:
        run, name = self.run, f"{arm}-{index}"
        root, repository, harness_folder = await self.lay_out(arm, plan, ref=plan["refs"][arm], name=name)
        start = await files.commit_of(repository, "HEAD", self.env)
        run.worktree = root
        budget = self.arm_budget(2 * self.k)
        if budget is not None:
            run.spec["budget"] = budget
        run.watchdog.spent_usd = 0.0
        figures = SessionFigures()
        run.listeners.append(figures)
        prompt = probes.probe_prompt(self.probe["task"], folder=repository.name, harness_folder=harness_folder)
        started, error, usage = run.loop.time(), None, None
        try:
            await self.conversation.turns(cls, prompt, None)
            usage = run.outcome.usage if run.outcome else None
        except RunFailed as exc:
            error, usage = exc.error, exc.fields.get("usage")
            run.note(f"Session {index} of arm {arm}: the agent's turn did not end ({exc.error}); its work is checked.")
        finally:
            run.listeners.remove(figures)
        duration_ms = int((run.loop.time() - started) * 1000)
        self.usages.append(usage)
        trace = await self.trace(name, repository, start, figures)
        code = await self.verify_session(arm, index, repository, trace)
        return {
            "arm": arm,
            "index": index,
            "passed": code == 0,
            "exit_code": code,
            "cost_usd": usage_cost(usage),
            "turns": figures.turns,
            "duration_ms": duration_ms,
            "runtime": run.runtime,
            "model": figures.model or run.spec.get("model"),
            "agent_error": shorten(error, probes.MAX_REASON_CHARS) if error else None,
            "session_id": self.conversation.session_id,
        }

    async def trace(self, name: str, repository: Path, start: str | None, figures: SessionFigures) -> Path:
        changed = await files.changed_since(repository, start, self.env) if start else []
        folder = self.directory.path / TRACES
        folder.mkdir(mode=0o700, exist_ok=True)
        path = folder / f"{name}.json"
        body = {"commands": figures.commands, "files": changed[: probes.MAX_FILES]}
        path.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
        os.chmod(path, 0o444)
        return path

    async def verify_session(self, arm: str, index: int, repository: Path, trace: Path) -> int:
        run = self.run
        run.check()
        started = run.loop.time()
        code, _ = await verify.run_untrusted(
            run, self.probe["verify"], repository, extra_env={probes.TRACE_ENV: str(trace)}
        )
        duration_ms = int((run.loop.time() - started) * 1000)
        text = f"Session {index} of arm {arm}: the probe's verify exited {code} in {duration_ms / 1000:.1f}s."
        run.event("system", {"text": text, "arm": arm, "index": index, "exit_code": code, "duration_ms": duration_ms})
        return code

    async def post(self, body: dict) -> None:
        run = self.run
        try:
            await run.daemon.hub.probe(run.id, body, run.probe_key)
        except HubProblem as exc:
            raise RunFailed(f"the hub did not take the probe's result: {exc}") from None
