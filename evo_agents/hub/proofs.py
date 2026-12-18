"""The proof of each acceptance criterion a step names: one line per criterion when the step is reported done.
Standard library only: the worker and the hub both import it."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Literal, get_args
from urllib.parse import urlsplit

from evo_agents.hub import outputs

CRITERION_ID = re.compile(r"a\d+")
Kind = Literal["test", "command", "n/a", "output", "url"]
KINDS: tuple[str, ...] = get_args(Kind)
NA = "n/a"
OUTPUT, URL = "output", "url"
EVIDENCE = (OUTPUT, URL)
OUTPUT_PREFIX = "output:"
ENVIRONMENT = re.compile(r"\s+env:\s*")
WEB = re.compile(r"https?://\S+")
MAX_ENVIRONMENT_CHARS = 200
USE_CASE_CRITERION = re.compile(r"\b(?P<use_case>UC\s+[A-Za-z0-9][\w.-]*\w)\s+(?P<criterion>ac[1-9]\d{0,3})\b")
MAX_PROOF_CHARS = 2000
MAX_PROOFS = 50
CRITERION_CHARS = 600
TEST = re.compile(r"(?P<path>[^\s:]+\.\w+)::(?P<name>[\w.:-]+(?:\[[^\]\s]*\])?)")
FLAG = "--proof"
RESULT_KEY = "proofs"


class ProofProblem(ValueError):
    pass


def _line(value, limit: int) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def criteria(plan: Mapping | None, step: Mapping | None) -> list[tuple[str, str]]:
    named = step.get("acceptance") if isinstance(step, Mapping) else None
    if named is None:
        return []
    words: list[str] = []
    for item in named if isinstance(named, list) else [named]:
        words += CRITERION_ID.findall(str(item)) if isinstance(item, str) else []
    held = plan.get("acceptance") if isinstance(plan, Mapping) else None
    texts = {
        str(item["id"]): item.get("criterion")
        for item in (held if isinstance(held, list) else [])
        if isinstance(item, Mapping) and item.get("id") is not None
    }
    found = []
    for word in dict.fromkeys(w for w in words if CRITERION_ID.fullmatch(w)):
        if word in texts:
            found.append((word, _line(texts[word] or "", CRITERION_CHARS)))
    return found


def parse(given: str) -> dict:
    key, sep, value = given.partition("=")
    key, value = key.strip(), value.strip()
    if not sep or not CRITERION_ID.fullmatch(key):
        raise ProofProblem(
            f"{FLAG} takes ID=VALUE, the id of a criterion (a4) and its proof: path::test_name, a command, "
            f"output:FILE env: ENV, URL env: ENV, or n/a: why; not {_line(given, 80)!r}"
        )
    return proof(key, value)


def proof(key: str, value: str) -> dict:
    if not value or "\n" in value or len(value) > MAX_PROOF_CHARS:
        raise ProofProblem(f"the proof of {key} is one line of 1 to {MAX_PROOF_CHARS} characters")
    if value.lower().startswith(NA):
        reason = value[len(NA) :].lstrip(" :-").strip()
        if not reason:
            raise ProofProblem(f"the proof of {key} is n/a without a reason: give it as {key}=n/a: why")
        return {"id": key, "kind": NA, "reason": reason}
    if value.lower().startswith(OUTPUT_PREFIX) or WEB.match(value):
        return _evidence(key, value)
    kind = "test" if TEST.fullmatch(value) else "command"
    return {"id": key, "kind": kind, "locator": value}


def _evidence(key: str, value: str) -> dict:
    parts = ENVIRONMENT.split(value, maxsplit=1)
    where, environment = parts[0].strip(), (parts[1].strip() if len(parts) == 2 else "")
    kind = OUTPUT if where.lower().startswith(OUTPUT_PREFIX) else URL
    form = f"{key}=output:FILE env: ENV" if kind == OUTPUT else f"{key}=URL env: ENV"
    if not environment or len(environment) > MAX_ENVIRONMENT_CHARS:
        raise ProofProblem(
            f"the proof of {key} names the environment it was checked on, in 1 to {MAX_ENVIRONMENT_CHARS} "
            f"characters: {form}"
        )
    if kind == OUTPUT:
        try:
            where = outputs.check_name(where[len(OUTPUT_PREFIX) :])
        except ValueError as exc:
            raise ProofProblem(
                f"the proof of {key} is a file by its path under {outputs.OUTPUTS_DIR}/: {exc}"
            ) from None
    else:
        parts = urlsplit(where)
        if parts.scheme not in ("http", "https") or not parts.netloc or " " in where:
            raise ProofProblem(f"the proof of {key} is an http or https URL: {form}")
    return {"id": key, "kind": kind, "locator": where, "environment": environment}


def use_case_criteria(text) -> list[tuple[str, str]]:
    found = USE_CASE_CRITERION.finditer(str(text or ""))
    return list(dict.fromkeys((" ".join(m["use_case"].split()), m["criterion"]) for m in found))


def linked(wanted: list[tuple[str, str]]) -> list[str]:
    return [key for key, text in wanted if use_case_criteria(text)]


def unproved(ids: Iterable[str], proofs: list[dict]) -> str | None:
    by_id = {item.get("id"): item for item in proofs}
    wrong = [key for key in ids if key in by_id and by_id[key].get("kind") not in EVIDENCE]
    if not wrong:
        return None
    return (
        f"{', '.join(wrong)} names a criterion of a use case, so its proof is what a check on the environment "
        f"showed, never n/a, a test or a command: give {FLAG} ID=output:FILE env: ENV (a file under {outputs.OUTPUTS_DIR}/) "
        f"or {FLAG} ID=URL env: ENV"
    )


def use_case_results(plan: Mapping | None, step: Mapping | None, given: Iterable[Mapping]) -> list[tuple]:
    held = plan.get("acceptance") if isinstance(plan, Mapping) else None
    texts = {
        str(item["id"]): item.get("criterion")
        for item in (held if isinstance(held, list) else [])
        if isinstance(item, Mapping) and item.get("id") is not None
    }
    by_id = {item.get("id"): item for item in given if isinstance(item, Mapping)}
    found = []
    for key, _ in criteria(plan, step):
        proof = by_id.get(key)
        if proof is not None and proof.get("kind") in EVIDENCE:
            found += [(use_case, criterion, proof) for use_case, criterion in use_case_criteria(texts.get(key))]
    return found


def parse_all(given: Iterable[str]) -> list[dict]:
    proofs = [parse(item) for item in given]
    _once(proofs)
    return proofs


LIST_VALUE_KEYS = ("proof", "value", "locator")


def _entries(given) -> list[tuple[str, object]]:
    if isinstance(given, Mapping):
        return list(given.items())
    if not isinstance(given, list):
        raise ProofProblem(
            f'"{RESULT_KEY}" is {_shape(given)}, not an object: give {{"a4": "path::test_name"}}, one entry for each '
            "criterion"
        )
    pairs = []
    for item in given:
        if isinstance(item, str):
            key, sep, value = item.partition("=")
            pairs.append((key.strip(), value if sep else None))
        elif isinstance(item, Mapping):
            pairs.append((str(item.get("id", "")), next((item[k] for k in LIST_VALUE_KEYS if k in item), None)))
        else:
            raise ProofProblem(
                f'"{RESULT_KEY}" lists {_shape(item)}: give "a4=VALUE" or {{"id": "a4", "proof": "..."}}'
            )
    return pairs


def from_result(data) -> list[dict] | None:
    given = data.get(RESULT_KEY) if isinstance(data, Mapping) else None
    if given is None:
        return None
    proofs = []
    for key, value in _entries(given):
        if not CRITERION_ID.fullmatch(str(key)):
            raise ProofProblem(f'"{RESULT_KEY}" has {str(key)[:40]!r}, which is not the id of a criterion (a4)')
        if not isinstance(value, str):
            raise ProofProblem(
                f'"{RESULT_KEY}" gives {key} {_shape(value)}, not one string: a criterion takes one proof, the test '
                'that proves it ("path::test_name"), one command that runs every test that proves it, or "n/a: why"'
            )
        proofs.append(proof(str(key), value.strip()))
    return proofs


def _shape(value) -> str:
    if isinstance(value, list):
        return f"a list of {len(value)}"
    if isinstance(value, Mapping):
        return "an object"
    if value is None or isinstance(value, bool):
        return json.dumps(value)
    return "a number" if isinstance(value, (int, float)) else "a string"


def _once(proofs: list[dict]) -> None:
    seen: set[str] = set()
    for item in proofs:
        if item["id"] in seen:
            raise ProofProblem(f"{item['id']} has more than one proof: give one line per criterion")
        seen.add(item["id"])
    if len(proofs) > MAX_PROOFS:
        raise ProofProblem(f"at most {MAX_PROOFS} proofs")


def problem(wanted: list[tuple[str, str]], proofs: list[dict]) -> str | None:
    try:
        _once(proofs)
    except ProofProblem as exc:
        return str(exc)
    ids = [key for key, _ in wanted]
    extra = [item["id"] for item in proofs if item["id"] not in ids]
    if not ids and not extra:
        return None
    if not ids:
        return f"the step names no criterion of the plan's acceptance, so it takes no proof (given for {extra[0]})"
    if extra:
        return f"the step names {', '.join(ids)}, not {', '.join(extra)}: give proofs of its own criteria only"
    given = {item["id"] for item in proofs}
    missing = [(key, text) for key, text in wanted if key not in given]
    if not missing:
        return unproved(linked(wanted), proofs)
    listed = "; ".join(f"{key}: {_line(text, 160)}" if text and text != key else key for key, text in missing)
    return (
        f"each criterion the step names needs one line of proof, and {len(missing)} has none ({listed}); give "
        f"{FLAG} ID=path::test_name, {FLAG} ID=COMMAND, {FLAG} ID=output:FILE env: ENV, {FLAG} ID=URL env: ENV or "
        f"{FLAG} ID=n/a: why for each"
    )


def missing_output(item: Mapping, base) -> str | None:
    if item.get("kind") != OUTPUT:
        return None
    if base is None:
        return f"the run has no {outputs.OUTPUTS_DIR}/ for {item.get('locator')}"
    root = Path(base).resolve()
    path = (root / str(item.get("locator") or "")).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return f"{item.get('locator')} is not a file under the run's {outputs.OUTPUTS_DIR}/"
    return None


def missing_test(item: Mapping, root) -> str | None:
    found = TEST.fullmatch(str(item.get("locator") or "")) if item.get("kind") == "test" else None
    if found is None:
        return None
    base = Path(root).resolve()
    path = (base / found["path"]).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        return f"{found['path']} is not a file of the repo's worktree"
    name = re.sub(r"\[.*\]$", "", found["name"]).split("::")[-1]
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"{found['path']} cannot be read: {exc}"
    if not re.search(rf"\b{re.escape(name)}\b", text):
        return f"{found['path']} has no test named {name}"
    return None


def stored(proofs: Iterable[Mapping]) -> list[dict]:
    keep = {
        "test": ("id", "kind", "locator"),
        "command": ("id", "kind", "locator"),
        NA: ("id", "kind", "reason"),
        OUTPUT: ("id", "kind", "locator", "environment", "output_id"),
        URL: ("id", "kind", "locator", "environment"),
    }
    return [
        {key: item[key] for key in keep[item["kind"]] if item.get(key) is not None}
        for item in proofs
        if item.get("kind") in keep
    ]


def locator(item: Mapping) -> str:
    kind = item.get("kind")
    if kind == "test":
        return f"test {_line(item.get('locator', ''), 400)}"
    if kind == "command":
        return f"command `{_line(item.get('locator', ''), 400)}`"
    if kind in EVIDENCE:
        where = "the run's output" if kind == OUTPUT else "URL"
        environment = _line(item.get("environment", ""), 100)
        return f"{where} {_line(item.get('locator', ''), 400)}, checked on {environment}"
    return "n/a (the Builder says it does not apply)"


def judge_lines(plan: Mapping | None, step: Mapping) -> list[str]:
    wanted = criteria(plan, step)
    if not wanted:
        return []
    held = step.get("proofs")
    by_id = {
        str(item.get("id")): item for item in (held if isinstance(held, list) else []) if isinstance(item, Mapping)
    }
    lines = ["Acceptance:"]
    for key, text in wanted:
        lines.append(f"- {key}: {text}")
        if key in by_id:
            lines.append(f"  Proof: {locator(by_id[key])}")
    return lines


EVIDENCE_HOW = (
    f"A criterion that names a criterion of a use case (UC ORD-1 ac2) is proved by checking it on its environment, "
    f"never by n/a, a test or a command: leave what the check showed in {outputs.OUTPUTS_DIR}/ and give "
    f"output:FILE env: ENV (FILE its path there), or give URL env: ENV for a page that shows it; the hub records it "
    "as the passed result of that criterion, with the run as its recorder."
)


def prompt_lines(wanted: list[tuple[str, str]], how: str) -> list[str]:
    if not wanted:
        return []
    return [
        "## Acceptance criteria of the step",
        *(f"- {key}: {text}" for key, text in wanted),
        how,
        *([EVIDENCE_HOW] if linked(wanted) else []),
    ]


def worker_how() -> str:
    return (
        f"Report done with one {FLAG} ID=VALUE for each criterion above: the test that proves it (path::test_name), "
        f"the command that shows it, or n/a: why; done without a line for each is refused."
    )


def result_how() -> str:
    return (
        f'Add "{RESULT_KEY}" to the result file: an object with one entry for each criterion above, its id to one '
        'string, never a list: the test that proves it ("path::test_name"), one command that shows it (a command '
        'that runs several tests when one is not enough), or "n/a: why"; without one for each, the run fails.'
    )
