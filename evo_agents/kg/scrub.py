"""Secrets in text, for the hub's scrub of blobs, run logs and graph rows. It never returns, prints or logs a value."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from evo_agents.kg.corpus import Corpus
from evo_agents.kg.redact import redact_file
from evo_agents.secret_patterns import PROVIDER_KEYS, SENTENCE_PASSWORD, TELEGRAM_BOT_TOKEN

BLOB_REF = re.compile(r"sha256:([0-9a-f]{64})")
MIN_STRING = 8
# Every pattern evo_agents.kg.redact adds needs its condition here: tests/kg/test_scrub.py checks each case.
NAME_END = re.compile(r"(?:word|wd|phrase|secret|[iset_-]key|token)[\"']?[ \t]*[=:]")
URI_WITH_PASSWORD = re.compile(r"://[^:/@\s]*:[^@\s/]+@")
# A part of each provider's prefix (evo_agents.secret_patterns.PROVIDER_KEYS): a fine-grained GitHub token holds _pat_.
KEY_PREFIXES = ("sk-", "AKIA", "ASIA", "ABIA", "ACCA", "A3T", "xox", "AIza", "_pat_")
KEY_PREFIXES += tuple(f"gh{kind}_" for kind in "opsur") + tuple(f"ev{kind}_" for kind in "hsw")

SENTENCE_WORDS = ("kh", "pass", "pwd")


def might_hold_secret(text: str) -> bool:
    low = text.lower()
    if "private key" in low or NAME_END.search(low):
        return True
    if "://" in text and URI_WITH_PASSWORD.search(text):
        return True
    if any(word in low for word in SENTENCE_WORDS) and SENTENCE_PASSWORD.search(text):
        return True
    if ":" in text and TELEGRAM_BOT_TOKEN.search(text):
        return True
    if not any(prefix in text for prefix in KEY_PREFIXES):
        return False
    return any(pattern.search(text) for _, pattern in PROVIDER_KEYS)


def secrets_in(text: str, path: str = "") -> dict[str, int]:
    if not might_hold_secret(text):
        return {}
    return redact_file(text, path)[1]


def blob_secrets(text: str, paths: Iterable[str] = ()) -> dict[str, int]:
    if not might_hold_secret(text):
        return {}
    for path in sorted(name for name in paths if name) or [""]:
        found = redact_file(text, path)[1]
        if found:
            return found
    return {}


def _strings(value) -> Iterator[str]:
    if isinstance(value, str):
        if len(value) >= MIN_STRING:
            yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _most(*found: dict[str, int]) -> dict[str, int]:
    most: dict[str, int] = {}
    for counts in found:
        for kind, count in counts.items():
            most[kind] = max(most.get(kind, 0), count)
    return dict(sorted(most.items()))


def secrets_in_json(text: str) -> dict[str, int]:
    try:
        value = json.loads(text)
    except ValueError:
        return secrets_in(text)
    return _most(secrets_in(text), secrets_in("\n".join(_strings(value))))


def blob_refs(record: dict) -> list[str]:
    refs = []
    body = record.get("body")
    for part in [body] + list(record.get("fragments") or []):
        if isinstance(part, dict) and isinstance(part.get("blob"), str):
            found = BLOB_REF.fullmatch(part["blob"])
            if found:
                refs.append(found[1])
    return refs


def item_path(record: dict) -> str:
    props = record.get("props")
    path = props.get("path") if isinstance(props, dict) else None
    return path if isinstance(path, str) else ""


@dataclass
class RunSummary:
    run_id: str | None
    source: str | None
    refs: set[str]
    full: bool
    paths: dict[str, set[str]] = field(default_factory=dict)


def run_summary(path: Path) -> RunSummary:
    summary = RunSummary(None, None, set(), False)
    listed = ended = False
    for record in Corpus.read_log(path):
        kind = record.get("type")
        if kind == "run":
            summary.run_id, summary.source = record.get("run_id"), record.get("source")
        elif kind == "item":
            refs = blob_refs(record)
            summary.refs.update(refs)
            name = item_path(record)
            for ref in refs if name else ():
                summary.paths.setdefault(ref, set()).add(name)
        elif kind == "listing":
            listed = listed or record.get("complete") is True
        elif kind == "run_end":
            ended = record.get("status") == "ok"
    summary.full = listed and ended
    return summary


def row_secrets(text: str | None, document: str | None) -> dict[str, int]:
    return _most(secrets_in(text or ""), secrets_in_json(document) if document else {})
