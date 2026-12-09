"""Data loss prevention of a project: the rules that find sensitive text in what a model call sends, and the policy.

docs/hub.md, section Data loss prevention, describes the design."""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

MODES = ("off", "redact", "block")
DEFAULT_KINDS = ("cif", "national_id", "account_number", "financial_figure", "contract_keyword")
KINDS = (*DEFAULT_KINDS, "card_number", "contract_number", "customer_phone")
SURFACES = ("gateway_proxy", "hub_runtime")
ACTIONS = ("redacted", "blocked")
CALL_ACTIONS = ("sent", *ACTIONS)
MAX_KEYWORDS = 50
MAX_KEYWORD_CHARS = 100
MAX_INSPECT_BYTES = 256 * 1024

CONTRACT_KEYWORDS = (
    "confidential contract",
    "strictly confidential",
    "non-disclosure agreement",
    "hop dong mat",
    "tuyet mat",
    "bao mat noi bo",
)

DIGITS = r"(?<![\dA-Za-z])"
END = r"(?![\dA-Za-z])"
PHONE_GAP = r"[\s.()-]{0,2}"
CONTRACT_TYPES = r"(?:HDTD|HDTC|HDBL|HDV|HDMB|HDDV|HD)"
PATTERNS: dict[str, re.Pattern] = {
    "cif": re.compile(rf"\bCIF[\s:#.-]*\d{{6,12}}{END}", re.IGNORECASE),
    "national_id": re.compile(
        rf"(?:\b(?:CCCD|CMND)[\s:#.-]*(?:so\b[\s:#.-]*)?)?{DIGITS}0(?:0[1-9]|[1-8]\d|9[0-6])[0-9]\d{{8}}{END}"
        rf"|\bCMND[\s:#.-]*(?:so\b[\s:#.-]*)?\d{{9}}{END}",
        re.IGNORECASE,
    ),
    "account_number": re.compile(
        rf"\b(?:account(?:\s+(?:no\.?|number))?|acct|a/c|STK|so\s+tai\s+khoan|tai\s+khoan)[\s:#.-]*"
        rf"\d(?:[\s-]?\d){{7,18}}{END}",
        re.IGNORECASE,
    ),
    "financial_figure": re.compile(
        r"\$\s?\d{1,3}(?:[,.]\d{3})+(?:[.,]\d+)?|\$\s?\d{4,}(?:[.,]\d+)?"
        rf"|{DIGITS}\d{{1,3}}(?:[,. ]\d{{3}})+(?:[.,]\d+)?\s?(?:VND|USD|EUR|dong|ty|trieu|billion|million)\b"
        rf"|{DIGITS}\d{{4,}}(?:[.,]\d+)?\s?(?:VND|USD|EUR|dong|ty|trieu|billion|million)\b",
        re.IGNORECASE,
    ),
    "card_number": re.compile(rf"{DIGITS}\d(?:[ -]?\d){{12,18}}{END}"),
    "contract_number": re.compile(
        rf"(?:\b(?:so\s+)?hop\s+dong(?:\s+(?:tin\s+dung|vay|the\s+chap|bao\s+lanh))?(?:[\s:#.-]*(?:so|no\.?))?"
        rf"|\bcontract(?:\s+(?:no\.?|number))?|\b{CONTRACT_TYPES}(?:\s*(?:so|no\.?)|\s*[:#]|(?=-)))"
        rf"[\s:#.-]*(?=[A-Z0-9/._-]*\d{{3}})[A-Z0-9][A-Z0-9/._-]{{4,40}}(?<![/._-]){END}"
        rf"|{DIGITS}\d{{1,8}}/\d{{2,4}}/{CONTRACT_TYPES}(?:[/-][A-Z0-9]+)*{END}",
        re.IGNORECASE,
    ),
    "customer_phone": re.compile(
        rf"(?:(?<![\dA-Za-z+])\(?\+\s?84\)?|(?<![\dA-Za-z+])84(?=[\s.-]?[35789])|(?<![\dA-Za-z+])\(?0)"
        rf"{PHONE_GAP}(?:[35789](?:{PHONE_GAP}\d){{8}}|2\d(?:{PHONE_GAP}\d){{8}}){END}",
        re.IGNORECASE,
    ),
}


def fold(text: str) -> str:
    out = []
    for char in text:
        if char in "đĐ":
            out.append("d" if char == "đ" else "D")
            continue
        bare = unicodedata.normalize("NFD", char)[0]
        out.append(bare if len(bare) == 1 else char)
    return "".join(out)


@dataclass(frozen=True)
class Policy:
    mode: str = "off"
    kinds: tuple[str, ...] = DEFAULT_KINDS
    keywords: tuple[str, ...] = ()

    @property
    def on(self) -> bool:
        return self.mode != "off" and bool(self.kinds)


@dataclass
class Scan:
    text: str
    counts: Counter = field(default_factory=Counter)
    blocked: bool = False

    def add(self, other: Scan) -> None:
        self.counts.update(other.counts)
        self.blocked = self.blocked or other.blocked


def luhn(digits: str) -> bool:
    total = 0
    for at, char in enumerate(reversed(digits)):
        number = int(char) * (2 if at % 2 else 1)
        total += number - 9 if number > 9 else number
    return total % 10 == 0


def _kept(kind: str, value: str) -> bool:
    return kind != "card_number" or luhn(re.sub(r"\D", "", value))


def _keyword_pattern(policy: Policy) -> re.Pattern | None:
    words = sorted({fold(word).strip().lower() for word in (*CONTRACT_KEYWORDS, *policy.keywords) if word.strip()})
    if not words:
        return None
    alternatives = "|".join(r"\s+".join(map(re.escape, word.split())) for word in sorted(words, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)


def _spans(policy: Policy, folded: str) -> list[tuple[int, int, str]]:
    found: list[tuple[int, int, str]] = []
    for kind in KINDS:
        if kind not in policy.kinds:
            continue
        pattern = _keyword_pattern(policy) if kind == "contract_keyword" else PATTERNS[kind]
        if pattern is not None:
            found += [(m.start(), m.end(), kind) for m in pattern.finditer(folded) if _kept(kind, m.group())]
    found.sort(key=lambda span: (span[0], -(span[1] - span[0])))
    kept: list[tuple[int, int, str]] = []
    for span in found:
        if not kept or span[0] >= kept[-1][1]:
            kept.append(span)
    return kept


def apply(policy: Policy, text: str) -> Scan:
    if not policy.kinds or not text:
        return Scan(text)
    spans = _spans(policy, fold(text))
    if not spans:
        return Scan(text)
    counts = Counter(kind for _, _, kind in spans)
    if policy.mode == "off":
        return Scan(text, counts)
    if policy.mode == "block":
        return Scan(text, counts, blocked=True)
    parts, at = [], 0
    for start, end, kind in spans:
        parts += [text[at:start], f"[REDACTED:{kind}]"]
        at = end
    parts.append(text[at:])
    return Scan("".join(parts), counts)


def _walk(policy: Policy, value, scan: Scan):
    if isinstance(value, str):
        found = apply(policy, value)
        scan.add(found)
        return found.text
    if isinstance(value, list):
        return [_walk(policy, item, scan) for item in value]
    if isinstance(value, dict):
        return {key: item if key in KEPT_KEYS else _walk(policy, item, scan) for key, item in value.items()}
    return value


KEPT_KEYS = frozenset({"model", "role", "type", "id", "tool_call_id", "name"})  # a call's routing, never content


def apply_json(policy: Policy, body):
    scan = Scan("")
    if not policy.kinds:
        return body, scan
    return _walk(policy, body, scan), scan


def apply_bytes(policy: Policy, content: bytes) -> tuple[bytes, Scan]:
    if not policy.kinds or not content:
        return content, Scan("")
    try:
        body = json.loads(content)
    except ValueError:
        found = apply(policy, content.decode("utf-8", "replace"))
        return found.text.encode(), found
    made, scan = apply_json(policy, body)
    if not scan.counts or not policy.on:
        return content, scan
    return json.dumps(made).encode(), scan
