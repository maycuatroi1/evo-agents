"""The hub's plans as the harness connector of ``kg sync`` reads them, in place of the read-only copies under plans/."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

from evo_agents.hub.client import Hub, HubError, NotSignedIn, load_credentials
from evo_agents.hub.mirror import check_summary, current_copy, mirror_path, plans_path, render


def plan_url(hub, project: str, plan_id: str) -> str:
    return f"{hub.url.rstrip('/')}/p/{quote(project, safe='')}/plans/{quote(plan_id, safe='')}"


def _fetched(hub, project: str, plan_id: str) -> dict:
    plan = hub.call("GET", plans_path(project, plan_id))
    if not isinstance(plan, dict) or plan.get("plan_id") != plan_id or (plan.get("body") or {}).get("id") != plan_id:
        raise HubError(f"the hub answered for plan {plan_id} with another plan")
    check_summary(plan, hub)
    if not isinstance(plan.get("label"), dict):
        raise HubError(f"the hub sent plan {plan_id} without its label")
    return plan


def read_plans(hub, root: Path, project: str, held: dict) -> dict:
    listed = hub.call("GET", plans_path(project))
    if not isinstance(listed, list):
        raise HubError(f"the hub at {hub.url} did not answer with a list of plans")
    plans = []
    for summary in sorted(listed, key=lambda s: str(s.get("plan_id"))):
        check_summary(summary, hub)
        plan_id = str(summary.get("plan_id"))
        known = held.get(plan_id) if isinstance(held.get(plan_id), dict) else {}
        same = (known.get("revision"), known.get("digest")) == (summary["revision"], summary["digest"])
        text = current_copy(mirror_path(root, summary.get("area"), plan_id), summary, project) if same else None
        label = known.get("label")
        if text is None or not isinstance(label, dict):
            summary = _fetched(hub, project, plan_id)
            text = render(summary["body"], project, summary["revision"], summary["digest"])
            label = summary["label"]
        mirror_path(root, summary.get("area"), plan_id)  # an area or id no copy could have is refused
        plans.append(
            {
                "plan_id": plan_id,
                "area": summary["area"],
                "revision": summary["revision"],
                "digest": summary["digest"],
                "label": label,
                "text": text,
                "updated_at": summary.get("updated_at"),
                "url": plan_url(hub, project, plan_id),
            }
        )
    return {"plans": plans}


def reader(hub=None) -> Callable:
    made: dict = {"hub": hub}

    def read(harness, project: str, held: dict | None) -> dict | None:
        try:
            if made["hub"] is None:
                credentials = load_credentials()
                made["hub"] = Hub(credentials.url, credentials.token)
            return read_plans(made["hub"], Path(harness.root), project, held or {})
        except NotSignedIn:
            return None
        except HubError as exc:
            return {"error": f"the plans of hub project {project} were not read ({exc}); plans/ holds what was used"}

    return read
