"""What a build's file holds beside evo_kgcore's own sections: the names of its tables, fields and extras, and how a
policy key, a label and a content hash are written in it."""

from __future__ import annotations

import json
from pathlib import Path

from evo_agents.kg.visibility import Visibility

LAYOUT = 1
PUBLIC, AUDIENCE, TRIGRAMS, CODE = "node_fts", "node_fts_aud", "node_tri", "code_fts"
KEY, NODE_ID, KIND, AUD = "key", "node_id", "kind", "aud"
HEAD, ASKED, CLUSTERS, REVIEW, COUNTS = "evo.head", "evo.asked", "evo.clusters", "evo.review", "evo.counts"


def file_key(content_hash: str) -> str:
    return content_hash.replace(":", "-")


def file_name(content_hash: str) -> str:
    import evo_kgcore

    return evo_kgcore.file_name(file_key(content_hash))


def current(path: Path, content_hash: str) -> bool:
    import evo_kgcore

    try:
        return evo_kgcore.peek(path) == (evo_kgcore.FORMAT_VERSION, file_key(content_hash))
    except (OSError, ValueError):
        return False


def label_value(label: tuple) -> list:
    return [label[0], label[1], label[2], sorted(label[3])]


def label_of(value: list) -> tuple:
    return value[0], value[1], value[2], frozenset(value[3])


def policy_bytes(key: tuple) -> bytes:
    return dumps([label_value(a) for a in key] if Visibility.guarded(key) else label_value(key))


def policy_key(data: bytes) -> tuple:
    value = json.loads(data)
    return tuple(label_of(a) for a in value) if value and isinstance(value[0], list) else label_of(value)


def dumps(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
