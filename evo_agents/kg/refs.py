"""The readable ids the kg tools print for nodes, and the argument names the tools take besides their own."""

from __future__ import annotations

RESERVED = frozenset({"commit", "dir", "plan", "repo", "requirement", "seam", "source", "symbol", "usecase"})
_FILE = ":file:"
_SYMBOL = "symbol:"

UNCOVERED_MARK = "no shown result holds:"

ALIASES = {
    "kg_search": {
        "q": "query",
        "text": "query",
        "term": "query",
        "kind": "kinds",
        "type": "kinds",
        "top_k": "limit",
        "max_results": "limit",
    },
    "kg_context": {
        "q": "query",
        "question": "query",
        "text": "query",
        "id": "ids",
        "node": "ids",
        "nodes": "ids",
        "budget": "budget_tokens",
        "max_tokens": "budget_tokens",
        "tokens": "budget_tokens",
        "token_budget": "budget_tokens",
        "depth": "hops",
    },
    "kg_node": {"node": "id", "node_id": "id", "ref": "id"},
    "kg_impact": {
        "node": "ids",
        "nodes": "ids",
        "node_ids": "ids",
        "symbol": "ids",
        "symbols": "ids",
        "files": "paths",
        "file": "paths",
        "path": "paths",
        "target": "paths",
        "targets": "paths",
        "changed": "paths",
        "name": "paths",
        "patch": "diff",
        "hops": "depth",
    },
    "kg_path": {
        "source": "from",
        "start": "from",
        "src": "from",
        "target": "to",
        "end": "to",
        "dst": "to",
        "hops": "max_hops",
        "depth": "max_hops",
    },
    "kg_more": {"id": "handle", "cursor": "handle"},
}


class UnknownArgument(Exception):
    pass


def readable(node_id: str) -> str:
    if node_id.startswith(_SYMBOL):
        rest = node_id[len(_SYMBOL) :]
        source, sep, path = rest.partition(":")
        return rest if sep and "::" in path and source not in RESERVED else node_id
    source, sep, path = node_id.partition(_FILE)
    if sep and path and source and ":" not in source and source not in RESERVED:
        return f"{source}:{path}"
    return node_id


def stored(ref: str) -> list[str]:
    out = [ref]
    source, sep, rest = ref.partition(":")
    if not sep or not rest or source in RESERVED or rest.startswith("file:"):
        return out
    if "::" in rest:
        out.append(_SYMBOL + ref)
    out.append(f"{source}{_FILE}{rest}")
    return out


def path_like(ref: str) -> bool:
    return ("/" in ref or "." in ref) and "::" not in ref and ref.partition(":")[0] not in RESERVED


def named_by(ref: str, name) -> bool:
    name = name.rstrip("/") if isinstance(name, str) else ""
    if not name or not ref.endswith(name) or len(ref) == len(name):
        return False
    return ref[-len(name) - 1] in ":/#"


def arguments(tool: str, args: dict, known: set[str], lists: set[str]) -> dict:
    out = {key: value for key, value in args.items() if key in known}
    aliases = ALIASES.get(tool, {})
    for key, value in args.items():
        if key in known:
            continue
        own = aliases.get(key)
        if own is None:
            names = ", ".join(sorted(known)) or "no argument"
            raise UnknownArgument(f"{tool} has no argument {key!r}; it takes {names}")
        if own in lists:
            given = out.get(own)
            given = [given] if isinstance(given, str) else list(given or [])
            out[own] = given + ([value] if isinstance(value, str) else list(value or []))
        elif own not in out:
            out[own] = value
    for key in lists & set(out):
        if isinstance(out[key], str):
            out[key] = [out[key]]
    return out
