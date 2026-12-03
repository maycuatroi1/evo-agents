"""The proof of each acceptance criterion a step names: one line per criterion when the step is reported done.

A step names criteria of the plan's ``acceptance`` by id in its own ``acceptance`` (``[a4, a9]``); only ``a<number>``
words that a criterion of the plan has as its id count, as ``harness._criteria_issues`` reads them, so a step of an
older plan that holds sentences there, or none, has no criteria and keeps the behaviour it had. Each criterion gets a
proof, given as ``ID=VALUE`` (``evo-agents worker step KEY done --proof``, or ``"proofs"`` of a step run's result
file):

- a test, ``path::name`` (``tests/hub/test_runs.py::test_x``, ``path::Class::test_y``): kind ``test``;
- ``n/a`` and why the criterion does not apply to this step (``n/a: an invariant this step leaves alone``): kind
  ``n/a``;
- a file the run left under its ``.evo-run/outputs/``, by its path there, and the environment it was checked on
  (``output:orders/ord-1.png env: staging``): kind ``output``, which the hub keeps as every output of the run;
- a page that shows it, and the environment (``https://lumenops.example/orders/1 env: staging``): kind ``url``;
- anything else on one line is a command that shows it holds: kind ``command``.

A criterion of the plan whose words name a criterion of a use case (``UC ORD-1 ac2``, ``use_case_criteria``) is
proved by an output or a URL alone, never ``n/a``: the hub records its proof as the passed result of that use case's
criterion, the run as its recorder (``evo_agents.hub.server.srs.service.acceptance.record_proofs``).

The plan's step keeps them as ``proofs``, a list of ``{"id", "kind", "locator"}`` (``{"id", "kind": "n/a",
"reason"}``; an output or a URL also has ``environment``, and an output the id of the run's output, ``output_id``, when
the worker knew it). A Judge reads the criterion of the plan and only the locator, a path or a command; never the
reason, which the Builder wrote. Standard library only: the worker and the hub both import it.
"""

from __future__ import annotations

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
EVIDENCE = (OUTPUT, URL)  # the kinds that prove a criterion of a use case
OUTPUT_PREFIX = "output:"
ENVIRONMENT = re.compile(r"\s+env:\s*")
WEB = re.compile(r"https?://\S+")
MAX_ENVIRONMENT_CHARS = 200  # tables.areas.srs.MAX_ENVIRONMENT_CHARS
# A criterion of a use case as a plan's criterion names it: the use case's code (``UC ORD-1``), then its id (``ac2``).
USE_CASE_CRITERION = re.compile(r"\b(?P<use_case>UC\s+[A-Za-z0-9][\w.-]*\w)\s+(?P<criterion>ac[1-9]\d{0,3})\b")
MAX_PROOF_CHARS = 2000  # one proof's locator or reason
MAX_PROOFS = 50
CRITERION_CHARS = 600  # the criterion of the plan, as a prompt shows it
# A test: a path with an extension, then ``::`` and the test's name (a class, a method, parameters in brackets).
TEST = re.compile(r"(?P<path>[^\s:]+\.\w+)::(?P<name>[\w.:-]+(?:\[[^\]\s]*\])?)")
FLAG = "--proof"
RESULT_KEY = "proofs"  # the key of a step run's result file


class ProofProblem(ValueError):
    """A proof, or the proofs of a report, that cannot be taken; ``str`` says why."""


def _line(value, limit: int) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def criteria(plan: Mapping | None, step: Mapping | None) -> list[tuple[str, str]]:
    """``(id, criterion)`` of each criterion of ``plan``'s acceptance that ``step``'s acceptance names, in the step's
    order, once each; empty for a step that names none."""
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
    """The proof ``ID=VALUE`` stands for; ProofProblem when it is not one."""
    key, sep, value = given.partition("=")
    key, value = key.strip(), value.strip()
    if not sep or not CRITERION_ID.fullmatch(key):
        raise ProofProblem(
            f"{FLAG} takes ID=VALUE, the id of a criterion (a4) and its proof: path::test_name, a command, "
            f"output:FILE env: ENV, URL env: ENV, or n/a: why; not {_line(given, 80)!r}"
        )
    return proof(key, value)


def proof(key: str, value: str) -> dict:
    """The proof of criterion ``key`` that ``value`` gives; ProofProblem for an empty, multi-line or long one, and for
    ``n/a`` without a reason."""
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
    """The proof ``output:FILE env: ENV`` or ``URL env: ENV`` of criterion ``key``; ProofProblem without the
    environment, for a path that leaves .evo-run/outputs/, and for a URL with no host."""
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
    """``(use case, criterion)`` of each criterion of a use case ``text`` names (``UC ORD-1 ac2``), once each."""
    found = USE_CASE_CRITERION.finditer(str(text or ""))
    return list(dict.fromkeys((" ".join(m["use_case"].split()), m["criterion"]) for m in found))


def linked(wanted: list[tuple[str, str]]) -> list[str]:
    """The ids of the criteria ``wanted`` (``criteria``) whose words name a criterion of a use case."""
    return [key for key, text in wanted if use_case_criteria(text)]


def unproved(ids: Iterable[str], proofs: list[dict]) -> str | None:
    """Why ``proofs`` do not prove the criteria ``ids``, each of which names a criterion of a use case: one is proved
    otherwise than by an output or a URL; None when none is."""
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
    """``(use case, criterion, proof)`` for each criterion of a use case that a criterion ``step`` names names in the
    plan's words, whole, with the proof of that criterion when it is an output or a URL: what the hub records as
    passed."""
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
    """The proofs of ``--proof`` given once per criterion; ProofProblem for one given twice."""
    proofs = [parse(item) for item in given]
    _once(proofs)
    return proofs


def from_result(data) -> list[dict] | None:
    """The proofs of a step run's result file (``"proofs"``: an object of criterion id to proof); None when it has
    none."""
    given = data.get(RESULT_KEY) if isinstance(data, Mapping) else None
    if given is None:
        return None
    if not isinstance(given, Mapping) or not all(isinstance(v, str) for v in given.values()):
        raise ProofProblem(f'"{RESULT_KEY}" is an object of criterion id to its proof, each a string')
    proofs = []
    for key, value in given.items():
        if not CRITERION_ID.fullmatch(str(key)):
            raise ProofProblem(f'"{RESULT_KEY}" has {str(key)[:40]!r}, which is not the id of a criterion (a4)')
        proofs.append(proof(str(key), value.strip()))
    return proofs


def _once(proofs: list[dict]) -> None:
    seen: set[str] = set()
    for item in proofs:
        if item["id"] in seen:
            raise ProofProblem(f"{item['id']} has more than one proof: give one line per criterion")
        seen.add(item["id"])
    if len(proofs) > MAX_PROOFS:
        raise ProofProblem(f"at most {MAX_PROOFS} proofs")


def problem(wanted: list[tuple[str, str]], proofs: list[dict]) -> str | None:
    """Why ``proofs`` do not prove the criteria ``wanted`` (``criteria``): one is missing, or one proves a criterion
    the step does not name; None when there is one proof for each."""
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
    """Why the output ``item`` proves with is not a file under ``base``, the run's .evo-run/outputs/; None for one
    that is, and for any other kind."""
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
    """Why the test ``item`` proves with is not in the worktree ``root``: its file is not there (or not under it), or
    holds no test of its name; None for a test that is, and for any other kind."""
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
    """The proofs as the plan's step keeps them: the keys of their kind alone."""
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
    """What a Judge reads of a proof: the test or the command, or n/a without the Builder's reason."""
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
    """The criteria ``step`` names, with the plan's words, each followed by the locator of its proof when the step
    holds one; empty for a step that names none."""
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


# How a criterion that names a criterion of a use case is proved, as the prompts of a step say it.
EVIDENCE_HOW = (
    f"A criterion that names a criterion of a use case (UC ORD-1 ac2) is proved by checking it on its environment, "
    f"never by n/a, a test or a command: leave what the check showed in {outputs.OUTPUTS_DIR}/ and give "
    f"output:FILE env: ENV (FILE its path there), or give URL env: ENV for a page that shows it; the hub records it "
    "as the passed result of that criterion, with the run as its recorder."
)


def prompt_lines(wanted: list[tuple[str, str]], how: str) -> list[str]:
    """The heading, the criteria and ``how`` the agent reports a proof of each, as a step's prompt shows them."""
    if not wanted:
        return []
    return [
        "## Acceptance criteria of the step",
        *(f"- {key}: {text}" for key, text in wanted),
        how,
        *([EVIDENCE_HOW] if linked(wanted) else []),
    ]


def worker_how() -> str:
    """How the agent of a plan run, or of a step's session, reports the proofs: with ``worker step KEY done``."""
    return (
        f"Report done with one {FLAG} ID=VALUE for each criterion above: the test that proves it (path::test_name), "
        f"the command that shows it, or n/a: why; done without a line for each is refused."
    )


def result_how() -> str:
    """How the agent of a step run reports them: in its result file."""
    return (
        f'Add "{RESULT_KEY}" to the result file: an object with one entry for each criterion above, its id to the test '
        'that proves it ("path::test_name"), the command that shows it, or "n/a: why"; without one for each, the '
        "run fails."
    )
