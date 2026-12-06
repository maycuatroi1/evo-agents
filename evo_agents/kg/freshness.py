"""Which commit each git source of a graph read, how far it is behind the remote's default branch, and links to the
source at that commit."""

from __future__ import annotations

import re

from evo_agents.kg.protocol import ID_PATTERN, TIME_PATTERN

SHA = re.compile(r"[0-9a-f]{7,64}")
ITEM = re.compile(ID_PATTERN)
TIME = re.compile(TIME_PATTERN)
REF = re.compile(r"[A-Za-z0-9._/@^~{}-]{1,200}")
URL = re.compile(r"https://[^\s\"'<>]{1,500}")
LABEL = re.compile(r"[a-z0-9_-]{1,40}(/[A-Za-z0-9_.-]{1,80})?")
SHORT = 7
FIELDS = ("commit", "ref", "at", "base", "behind", "url")


def _ref(value) -> str | None:
    return value if isinstance(value, str) and REF.fullmatch(value) else None


def _url(value) -> str | None:
    return value if isinstance(value, str) and URL.fullmatch(value) else None


def _item_read(cursor: dict) -> dict | None:
    item, at = cursor.get("item"), cursor.get("at")
    if isinstance(item, str) and ITEM.match(item) and isinstance(at, str) and TIME.match(at):
        found = {"item": item, "at": at}
        label = cursor.get("label")
        if isinstance(label, str) and LABEL.fullmatch(label):
            found["label"] = label
        return found
    return None


def read_of(cursor) -> dict | None:
    if isinstance(cursor, dict) and "item" in cursor:
        return _item_read(cursor)
    if not isinstance(cursor, dict) or not isinstance(cursor.get("commit"), str) or not SHA.fullmatch(cursor["commit"]):
        return None
    read = {"commit": cursor["commit"], "ref": _ref(cursor.get("ref")), "base": None, "behind": None}
    read["url"] = _url(cursor.get("url"))
    at = cursor.get("at")
    if isinstance(at, str) and TIME.match(at):
        read["at"] = at
    behind = cursor.get("behind")
    if _ref(cursor.get("base")) and type(behind) is int and behind >= 0:
        read.update(base=cursor["base"], behind=behind)
    blob = cursor.get("blob") if isinstance(cursor.get("blob"), dict) else {}
    if _url(blob.get("branch")) and _url(blob.get("commit")):
        read["blob"] = {"branch": blob["branch"], "commit": blob["commit"]}
    return read


def add_reads(coverage: dict, corpus) -> None:
    for entry in coverage.get("sources", []):
        read = read_of(corpus.cursor(entry["id"]))
        if read is not None:
            entry["read"] = read


def reads(coverage: dict | None) -> list[dict]:
    out = []
    for entry in (coverage or {}).get("sources", []):
        read = entry.get("read")
        if isinstance(read, dict) and isinstance(read.get("commit"), str):
            out.append({"source": entry["id"], **{key: read.get(key) for key in FIELDS}})
    return out


def _behind(read: dict) -> str | None:
    if read.get("base") and read.get("behind") is not None:
        return f"{read['behind']} behind {read['base']}"
    return None


def describe(read: dict) -> str:
    if "commit" not in read:
        label = f", label {read['label']}" if read.get("label") else ""
        return f"{read.get('item')} at {read.get('at')}{label}"
    at = read.get("at")
    behind = _behind(read)
    if behind and at:
        behind += " then"
    return (
        f"{read['commit'][:SHORT]} of {read.get('ref') or 'HEAD'}"
        + (f" at {at}" if at else "")
        + (f", {behind}" if behind else "")
    )


def brief(found: list[dict]) -> str | None:
    if not found:
        return None
    behind = [r for r in found if _behind(r) and r["behind"] > 0]
    unknown = [r for r in found if not _behind(r)]
    current = len(found) - len(behind) - len(unknown)
    parts = [
        f"commits read: {len(found)} source{'' if len(found) == 1 else 's'}, "
        + ("all current" if current == len(found) else f"{current} current")
    ]
    if behind:
        parts.append("behind: " + ", ".join(f"{r['source']} {r['commit'][:SHORT]} ({_behind(r)})" for r in behind))
    if unknown:
        parts.append("behind unknown: " + ", ".join(f"{r['source']} {r['commit'][:SHORT]}" for r in unknown))
    return "; ".join(parts)


class Links:
    def __init__(self, coverage: dict | None):
        self.prefixes: dict[str, tuple[str, str]] = {}
        for entry in (coverage or {}).get("sources", []):
            blob = (entry.get("read") or {}).get("blob")
            if isinstance(blob, dict) and _url(blob.get("branch")) and _url(blob.get("commit")):
                self.prefixes[entry["id"]] = (blob["branch"], blob["commit"])

    @classmethod
    def of(cls, store) -> Links:
        return cls(store.build_row()["coverage"])

    def at_commit(self, uri, source) -> str | None:
        prefixes = self.prefixes.get(source) if isinstance(source, str) else None
        if not isinstance(uri, str) or prefixes is None or not uri.startswith(prefixes[0]):
            return uri
        return prefixes[1] + uri[len(prefixes[0]) :]

    def node(self, n: dict) -> dict:
        props = n["props"]
        uri = self.at_commit(props.get("uri"), props.get("source"))
        return n if uri == props.get("uri") else {**n, "props": {**props, "uri": uri}}
