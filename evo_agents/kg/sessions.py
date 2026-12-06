"""Session labels: the join of the labels of everything one Claude Code session read through the kg tools."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from evo_agents.infra import lock as file_lock
from evo_agents.infra.files import JsonFile
from evo_agents.kg.corpus import kg_home
from evo_agents.kg.ids import utc_now
from evo_agents.kg.project import resolve_project
from evo_agents.schema.policy import EVERY, Label, Policy, audience_of

SESSION_VERSION = 1
TOOL_PREFIXES = ("mcp__plugin_evo-kg_evo-kg__", "mcp__evo-kg__")
READ_META = "evo-agents/read"
_UNSAFE = re.compile(r"[^A-Za-z0-9_-]")


def sessions_dir(home: Path | None = None) -> Path:
    return (home or kg_home()) / "sessions"


def safe_session_id(session_id) -> str | None:
    if not isinstance(session_id, str) or not session_id:
        return None
    clean = _UNSAFE.sub("_", session_id)[:96]
    if clean == session_id:
        return clean
    digest = hashlib.sha256(session_id.encode("utf-8", "surrogatepass")).hexdigest()[:16]
    return f"{clean.strip('_')[:64] or 'session'}-{digest}"


def session_path(session_id, home: Path | None = None) -> Path | None:
    name = safe_session_id(session_id)
    return None if name is None else sessions_dir(home) / f"{name}.json"


def current_session_id(payload: dict | None = None) -> str | None:
    sid = (payload or {}).get("session_id")
    return sid if isinstance(sid, str) and sid else os.environ.get("CLAUDE_CODE_SESSION_ID") or None


def read_session(session_id, home: Path | None = None) -> dict | None:
    path = session_path(session_id, home)
    if path is None:
        return None
    return JsonFile(path).read(accept=lambda data: isinstance(data, dict))


def session_audience(session_id, home: Path | None = None) -> list[str]:
    path = session_path(session_id, home)
    if path is None:
        return []
    try:
        record = _stored(path)
    except (OSError, ValueError) as exc:
        raise ValueError(f"the label of this session ({path}) cannot be read ({type(exc).__name__})") from None
    audience = audience_of(record.get("audience"))
    if EVERY in audience:
        raise ValueError(f"the label of this session ({path}) names an audience that cannot be read")
    return sorted(audience)


def describe(record: dict) -> str:
    location = record.get("location")
    where = "" if location in (None, "any") else f"/{location}"
    projects = ", ".join(record.get("projects") or []) or "no project"
    named = record.get("audience")
    audience = f", audience {' '.join(map(str, named))}" if isinstance(named, list) else ""
    return (
        f"session label {record.get('level')}{where},{record.get('integrity')} over {projects}{audience}:"
        f" {record.get('results_read', 0)} result(s) read, last at {record.get('last_updated')}"
    )


def structured_result(tool_response) -> dict | None:
    if isinstance(tool_response, str):
        try:
            tool_response = json.loads(tool_response)
        except ValueError:
            return None
    if isinstance(tool_response, list):
        for block in tool_response:
            meta = block.get("_meta") if isinstance(block, dict) else None
            if isinstance(meta, dict) and isinstance(meta.get(READ_META), dict):
                return meta[READ_META]
        for block in tool_response:
            if isinstance(block, dict) and block.get("type") == "text":
                found = structured_result(block.get("text"))
                if found is not None:
                    return found
        return None
    if not isinstance(tool_response, dict):
        return None
    if isinstance(tool_response.get("structuredContent"), dict):
        return tool_response["structuredContent"]
    if isinstance(tool_response.get("content"), list):
        return structured_result(tool_response["content"])
    return tool_response


def labels_in(data) -> tuple[list[dict], int]:
    labels: list[dict] = []
    ids: set[str] = set()
    stack = [data]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            label = current.get("label")
            if isinstance(label, dict) and "level" in label:
                labels.append(label)
                if isinstance(current.get("id"), str):
                    ids.add(current["id"])
            stack.extend(v for k, v in current.items() if k not in ("label", "props"))
        elif isinstance(current, list):
            stack.extend(current)
    return labels, len(ids)


def _policy(project: str | None) -> Policy:
    try:
        return resolve_project(project).policy
    except Exception:
        return Policy(project or "", {})


def _vocabulary(known: list[str], names) -> list[str]:
    out = list(known)
    for name in names:
        if isinstance(name, str) and name not in out:
            out.append(name)
    return out


def _rank(names: list[str], name) -> int:
    return names.index(name) if name in names else len(names) - 1  # missing: the highest (fail closed)


@contextlib.contextmanager
def _locked(path: Path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        file_lock.lock(fd)
        yield
    finally:
        os.close(fd)


def _stored(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"the session record {path.name} holds no JSON object")
    return data


def _write(path: Path, record: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp")  # mode 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(record, fh, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def record_read(session_id, data: dict, home: Path | None = None) -> dict | None:
    path = session_path(session_id, home)
    found, count = labels_in(data)
    given = data.get("results_read")
    if isinstance(given, int) and not isinstance(given, bool) and given >= 0:
        count = given
    if path is None or not found:
        return None
    project = data.get("project") if isinstance(data.get("project"), str) else None
    policy = _policy(project)
    project = project or policy.project or None

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path.parent, 0o700)
    with _locked(path.parent / ".lock"):
        old = _stored(path)
        entries = [*found, old] if old else found
        levels = _vocabulary(policy.levels, (e.get("level") for e in entries))
        locations = _vocabulary(policy.locations, (e.get("location") for e in entries))
        label: Label | None = None
        for entry in entries:
            projects = entry.get("projects")
            if not isinstance(projects, list):
                projects = [project] if project else []
            one = Label(
                _rank(levels, entry.get("level")),
                _rank(locations, entry.get("location")),
                "T" if entry.get("integrity") == "T" else "U",
                frozenset(p for p in projects if isinstance(p, str)),
                audience_of(entry.get("audience")),
            )
            label = one if label is None else label.join(one)
        previous = old.get("results_read")
        record = {
            "v": SESSION_VERSION,
            "session_id": session_id,
            "level": levels[label.level],
            "location": locations[label.location],
            "integrity": label.integrity,
            "projects": sorted(label.projects),
            "results_read": (previous if isinstance(previous, int) else 0) + count,
            "last_updated": utc_now(),
            **({"audience": sorted(label.audience)} if label.audience else {}),
        }
        _write(path, record)
    return record


def post_tool(payload, home: Path | None = None) -> dict | None:
    if not isinstance(payload, dict):
        return None
    tool = payload.get("tool_name")
    if not isinstance(tool, str) or not tool.startswith(TOOL_PREFIXES):
        return None
    data = structured_result(payload.get("tool_response"))
    if data is None:
        return None
    return record_read(payload.get("session_id"), data, home)
