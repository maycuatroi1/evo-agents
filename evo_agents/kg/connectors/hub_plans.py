"""The plans of the hub, for the harness connector of a harness whose harness.yaml names a hub project.

Each plan the hub holds becomes the item of its copy at the hub's revision and label (docs/kg.md, Plans of the hub)."""

from __future__ import annotations

from pathlib import Path

import yaml

from evo_agents.harness import HUB_KEY, hub_project, parse_yaml, plan_digest
from evo_agents.kg.connectors._files import file_item, git_blob_sha
from evo_agents.kg.ids import epoch_to_iso, parse_utc
from evo_agents.kg.protocol import finalize_item

AREAS = ("active", "completed")
HELD = ("area", "revision", "digest", "label", "updated_at", "url")


def plan_copy(rel: str) -> str | None:
    parts = rel.split("/")
    if len(parts) == 3 and parts[0] == "plans" and parts[1] in AREAS and parts[2].endswith(".yaml"):
        return parts[2][: -len(".yaml")]
    return None


def held_plans(cursor, project: str) -> dict:
    found = cursor.get("plans") if isinstance(cursor, dict) else None
    if not isinstance(found, dict) or found.get("project") != project or not isinstance(found.get("held"), dict):
        return {}
    return {pid: entry for pid, entry in found["held"].items() if isinstance(entry, dict)}


def known_copies(root: Path, project: str, held: dict) -> dict[str, dict]:
    found = {}
    for plan_id, entry in sorted(held.items()):
        if entry.get("area") not in AREAS:
            continue
        try:
            text = (root / "plans" / entry["area"] / f"{plan_id}.yaml").read_text(encoding="utf-8")
            data = parse_yaml(text)
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            continue
        hub = data.get(HUB_KEY) if isinstance(data, dict) else None
        key = {"project": project, "revision": entry.get("revision"), "digest": entry.get("digest")}
        if hub == key and plan_digest(data) == entry.get("digest"):
            found[plan_id] = {**entry, "plan_id": plan_id, "text": text}
    return found


def read(ctx, root: Path):
    project = hub_project(ctx.harness)
    if project is None:
        return {}, None
    held = held_plans(ctx.cursor, project)
    found = None
    if ctx.plans is not None:
        try:
            found = ctx.plans(ctx.harness, project, held)
        except Exception as exc:
            found = {"error": f"the plans of hub project {project} were not read ({type(exc).__name__})"}
        if found is not None and (found.get("error") or not isinstance(found.get("plans"), list)):
            yield {"type": "log", "level": "warning", "message": str(found.get("error") or "the hub sent no plans")}
            found = None
    if found is None:
        return known_copies(root, project, held), None
    plans = {plan["plan_id"]: plan for plan in found["plans"]}
    kept = {plan_id: {key: plan.get(key) for key in HELD} for plan_id, plan in sorted(plans.items())}
    return plans, {"plans": {"project": project, "held": kept}}


def _time(value) -> str | None:
    try:
        return value if isinstance(value, str) and parse_utc(value) else None
    except ValueError:
        return None


def item(sid: str, plan: dict, repo_name: str) -> dict:
    rel = f"plans/{plan['area']}/{plan['plan_id']}.yaml"
    text = plan["text"]
    rev_time = _time(plan.get("updated_at")) or epoch_to_iso(0)
    item = file_item(
        f"{sid}:file:{rel}",
        rel,
        text,
        rev=git_blob_sha(text.encode()),
        rev_time=rev_time,
        uri=plan.get("url"),
        kind="plan",
    )
    label = plan.get("label") if isinstance(plan.get("label"), dict) else {}
    item["label"] = {key: label[key] for key in ("level", "location") if isinstance(label.get(key), str)}
    if label.get("integrity") in ("T", "U"):
        item["label"]["integrity"] = label["integrity"]
    item["props"]["repo"] = repo_name
    return finalize_item(item)
