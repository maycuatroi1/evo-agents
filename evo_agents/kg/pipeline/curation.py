"""Curation: the hub's decisions on a project's graph (merge, link, deprecate), applied at the binding stage;
a decision whose ids the graph no longer holds is an orphan, never an error."""

from __future__ import annotations

import yaml

from evo_agents.kg.graph.model import Graph, edge_id
from evo_agents.kg.memo import Stage
from evo_agents.kg.pipeline.binding import BINDING_VERSION, binding_item, resolve
from evo_agents.kg.pipeline.stages import edge, item_unit

CURATION_VERSION = "1"
BINDING = Stage("binding", f"{BINDING_VERSION}.{CURATION_VERSION}")
CURATION_FACTS = ("same", "deprecate")


def is_curation(record: dict) -> bool:
    return bool((record.get("props") or {}).get("curation"))


def bind(record: dict, text: str | None, index: dict) -> list[dict]:
    if is_curation(record):
        return curation_item(record, text, index)
    return binding_item(record, text, index)


def _existing(value, index: dict) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    code_kinds = {i["kind"].lower(): i["kind"] for i in index.get("identifiers", [])}
    found, _create = resolve(value, index, code_kinds)
    return found


def _decision_facts(entry: dict, unit: str, index: dict) -> list[dict]:
    number, kind = entry.get("decision"), entry.get("kind")
    where = [[unit, f"decision {number}"]]
    if kind == "merge":
        ids = [_existing(value, index) for value in entry.get("ids") or []]
        if len(ids) < 2 or not all(ids):
            return []
        return [{"t": "same", "a": ids[0], "b": other, "units": [unit], "where": where} for other in ids[1:]]
    if kind == "link":
        src, dst, rel = _existing(entry.get("from"), index), _existing(entry.get("to"), index), entry.get("rel")
        if not (src and dst and isinstance(rel, str) and rel):
            return []
        props = {"decision": number}
        return [edge(src, rel, dst, [unit], props=props, status="declared", needs=[src, dst], where=where)]
    if kind == "deprecate":
        mark = {"reason": str(entry.get("reason") or ""), "decision": number}
        keys = ("id",) if entry.get("id") else ("from", "rel", "to")
        return [{"t": "deprecate", **{k: str(entry.get(k) or "") for k in keys}, **mark}]
    return []


def curation_item(record: dict, text: str | None, index: dict) -> list[dict]:
    unit = item_unit(record["id"])
    try:
        data = yaml.safe_load(text or "") or {}
    except yaml.YAMLError:
        return []
    entries = data.get("decisions") if isinstance(data, dict) else None
    facts: list[dict] = []
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict):
            facts.extend(_decision_facts(entry, unit, index))
    return facts


def split(facts: list[dict], deprecations: list[dict]) -> list[tuple[str, str]]:
    pairs = []
    for f in facts:
        if f["t"] == "same":
            pairs.append((f["a"], f["b"]))
        else:
            deprecations.append(f)
    return pairs


def apply(graph: Graph) -> dict:
    alias = {a: nid for nid, n in graph.nodes.items() for a in n.get("aliases") or []}

    def canon(x: str) -> str:
        return alias.get(x, x)

    marked = orphans = 0
    for f in graph.deprecations:
        if "id" in f:
            target = graph.nodes.get(canon(f["id"]))
        else:
            target = graph.edges.get(edge_id(canon(f["from"]), f["rel"], canon(f["to"])))
        if target is None:
            orphans += 1
            continue
        deprecated = {"reason": f["reason"], "decision": f["decision"]}
        target["props"] = {**(target.get("props") or {}), "deprecated": deprecated}
        if target.get("guards"):
            target["guards"] = [(label, {**props, "deprecated": deprecated}) for label, props in target["guards"]]
        marked += 1
    return {"deprecated": marked, "orphans": orphans}


__all__ = ["BINDING", "CURATION_FACTS", "CURATION_VERSION", "apply", "bind", "curation_item", "is_curation", "split"]
