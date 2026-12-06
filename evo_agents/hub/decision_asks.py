"""What a decision carries besides its question and options: the reason for its pick, the undo, and the evidence refs.

All of it is optional, so a worker or a skill that predates it still asks."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

MAX_REASON_CHARS = 500
MAX_UNDO_CHARS = 500
MAX_EVIDENCE = 20
MAX_REF_CHARS = 2048

RUN_REF = re.compile(r"^run:([1-9][0-9]{0,18})$")
OUTPUT_REF = re.compile(r"^output:([1-9][0-9]{0,18})$")
PROBLEM_REF = re.compile(r"^P-([1-9][0-9]{0,9})/E-([1-9][0-9]{0,9})$")
FORMS = (
    "run:ID, run:ID:SEQ, output:ID, P-<n>/E-<n>, an https URL, session:ID[:FIELD:INDEX], transcript:ID[:FILE]:LINE, "
    "code:REPO:PATH[:LINE] or memory:ID:REV"
)

ASK_RULE = (
    "- The person may answer on a phone, with one tap. Give every question that has a natural choice `--recommended "
    "KEY` and `--recommended-reason TEXT` (why that option, in a sentence or two); for an action, add `--reversible "
    "yes` with `--undo TEXT` (how to undo it) or `--reversible no`; and `--evidence REF` for each thing the question "
    "rests on, repeated: run:ID, output:ID, P-3/E-2, code:REPO:PATH or an https URL."
)


OWNER_ONLY_TEXT = {
    "product_scope": "what the product does or leaves out, its priorities",
    "people": "who is responsible or approves, or a message to a real person",
    "money": "spending money, buying a machine, a price",
    "irreversible": "an act on real data or a real environment that cannot be undone",
    "legal_privacy": "personal data, a license, compliance",
    "owner_voice": "a story, a taste or content only the owner has",
    "physical": "something a person must do in the physical world",
    "reach": "a step that needs access the run does not have",
    "card": "a class of action your autonomy card leaves at ask",
}
OWNER_ONLY_REASONS = tuple(OWNER_ONLY_TEXT)
CARD_REASON = "card"
REACH_REASON = "reach"
NO_RECOMMENDATION_REASONS = ("owner_voice", "physical")
RECOMMENDED_CATEGORIES = ("scope", "architecture", "triage")
OWNER_ONLY_RULE = (
    "- Ask the owner only what the owner alone can answer, and say why with `--owner-only REASON`, one of: "
    + "; ".join(f"{name} ({text})" for name, text in OWNER_ONLY_TEXT.items())
    + ". Every other choice is yours: make it, and write the choice, why and how to undo it on a line that starts "
    'with "Decision:". A question of scope, architecture or triage also carries `--recommended KEY` with '
    "`--recommended-reason TEXT` (not for owner_voice or physical) and `--reversible yes --undo TEXT` or "
    "`--reversible no`; the hub refuses one without them."
)


def for_orchestrator(owner_only: str | None, credential_request) -> bool:
    return owner_only == REACH_REASON or credential_request is not None


class RefProblem(ValueError):
    pass


def _https(ref: str) -> bool:
    if any(ch.isspace() or not ch.isprintable() for ch in ref):
        return False
    try:
        parts = urlsplit(ref)
    except ValueError:
        return False
    return parts.scheme == "https" and bool(parts.hostname)


def evidence_ref(text: str) -> str:
    ref = (text or "").strip()
    if not ref or len(ref) > MAX_REF_CHARS:
        raise RefProblem(f"a ref of evidence has 1 to {MAX_REF_CHARS} characters: {FORMS}")
    if RUN_REF.match(ref) or OUTPUT_REF.match(ref) or PROBLEM_REF.match(ref):
        return ref
    if ref[:8].lower() == "https://":
        if not _https(ref):
            raise RefProblem(f"evidence {ref[:80]!r} is not an https URL with a host")
        return ref
    # here, not at the top: review imports runs, whose prompts import ASK_RULE from this module
    from evo_agents.hub.curator.review import EVIDENCE_KINDS, EvidenceProblem, evidence_text, parse_evidence

    try:
        return evidence_text(parse_evidence(ref))
    except EvidenceProblem as exc:
        kind = ref.partition(":")[0]
        if kind == "run":
            raise RefProblem(f"run evidence is run:ID or run:ID:SEQ, whole numbers from 1, not {ref[:80]!r}") from None
        if kind in EVIDENCE_KINDS:
            raise RefProblem(str(exc)) from None
        raise RefProblem(f"evidence is {FORMS}, not {ref[:80]!r}") from None
