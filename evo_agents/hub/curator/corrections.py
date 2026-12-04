"""Whether a turn of a person corrects the agent (plan corrections-reach-every-run, criterion a5): ``is_correction``,
which ``review.is_correction`` is, for the facets, the excerpts, the friction windows and the Curator's lens
``corrections``. Standard library only, no model: it runs on every turn of every session the hub reads.

A turn is folded first (``fold``): lower case, Vietnamese diacritics dropped and đ read as d, blanks made one, so a
turn typed without diacritics reads as one typed with them. A cue is a phrase a correction turns on, in English or in
Vietnamese: a refusal at the start of the turn (no, wrong, sai, không phải), a reminder of what was said before (I told
you, đã bảo, nhắc mấy lần), a mistake said again (again, lại quên, vẫn còn), a ban on what the agent did (don't, đừng,
never), a question of why the agent did it (why did you, sao lại) or a judgement of its output (too long, AI slop, dài
quá). Some folded words mean two things in Vietnamese (``dung`` is both "đừng", don't, and "dùng", use): where the
turn has its diacritics, the cue reads them (STRICT); without, the folded cue asks for the words that follow it.

The turns a cue matches and that are not corrections are the polite ones that start with the same words (``không
sao``, no worries; ``no rush``) and requests that only sound like one; NOT_CORRECTION drops them first. The labelled
set of tests/hub/fixtures/corrections.jsonl measures it (tests/hub/test_review_model.py).
"""

from __future__ import annotations

import re
import unicodedata

_START = r"^\W*"


def fold(text: str) -> str:
    """``text`` lower case, without diacritics (đ as d) and with its blanks made one space."""
    lowered = (text or "").lower().replace("đ", "d")
    bare = "".join(ch for ch in unicodedata.normalize("NFD", lowered) if unicodedata.category(ch) != "Mn")
    return " ".join(bare.split())


def _has_marks(text: str) -> bool:
    """Whether ``text`` carries Vietnamese diacritics (or đ), so the cues read them."""
    lowered = (text or "").lower()
    return "đ" in lowered or any(unicodedata.category(ch) == "Mn" for ch in unicodedata.normalize("NFD", lowered))


# Folded cues, read on every turn.
CUES = re.compile(
    "|".join(
        (
            # a refusal at the start of the turn
            _START + r"(?:no|nope|wrong|stop|again|khong|ko|sai|chua dung|chua|thoi)\b",
            _START + r"(?:that'?s|this is|it'?s) not\b",
            r"\bnot what i\b",
            r"\b(?:khong|ko) phai\b",
            # a reminder of what was said before
            r"\bi (?:already )?(?:said|told you|asked)\b",
            r"\bas i said\b",
            r"\b(?:da|toi da|anh da|minh da|em da) (?:noi|bao|dan|nhac)\b",
            r"\b(?:toi|anh|minh|chi) bao (?:roi|may lan|bao nhieu lan)\b",
            r"\bnhac (?:may|bao nhieu|hoai|mai)\b",
            r"\bphai nhac\b",
            r"\bbao (?:may|bao nhieu) lan\b",
            # a mistake said again
            r"\bagain\b",
            r"\byou (?:forgot|missed|keep)\b",
            r"\b(?:lai|van) (?:quen|con|them|sai|viet|dung|bi)\b",
            r"\bquen (?:day|push|chay|test|ghi|cap nhat)\b",
            r"\blai .{1,40} (?:nua|nua a|nua roi)\b",
            r"\bnhu lan truoc\b",
            # a ban on what the agent did
            r"\b(?:don'?t|do not|never|stop)\b",
            r"\bshould(?: not|n'?t)? have\b",
            r"\bthis should\b",
            r"\binstead\b",
            r"\b(?:ko|khong) can\b",
            r"\bphai (?:viet|dung|chay|tach|la)\b.*\b(?:chu|ma)\b",
            r"\bchu (?:khong phai|khong)\b",
            # why the agent did it
            r"\bwhy (?:did|do|are|would) you\b",
            r"\b(?:sao|tai sao|vi sao) (?:lai|em lai|anh lai)\b",
            # a judgement of what it made
            r"\btoo (?:long|verbose|many)\b",
            r"\bai slop\b",
            r"\bslop\b",
            r"\b(?:dai|lang nhang|dai dong) (?:qua|vay|the)\b",
            r"\bqua dai\b",
        )
    )
)
# Cues whose folded form means something else too: read on a turn with its diacritics alone.
STRICT = re.compile(r"\bđừng\b|\bkhông\b.{0,30}\bđâu\b|\bkìa\b|\bchứ\b")
# Cues of a turn without diacritics that ask for the words after them: "dung" as "đừng" before a verb of doing.
BARE = re.compile(r"\bdung (?:de|lam|viet|dua|tao|them|in|push|merge|hoi|sua|xoa|doi|goi|chay|bao|noi|mo|co|nua)\b")
# Polite turns and requests that start with the words of a cue.
NOT_CORRECTION = re.compile(
    _START + r"(?:khong sao|ko sao|khong can gap|no rush|no problem|no worries|not yet|not now)\b"
)


def is_correction(turn: str) -> bool:
    """Whether a turn of a person reads as a correction of the agent (see the module's docstring)."""
    folded = fold(turn)
    if not folded or NOT_CORRECTION.search(folded):
        return False
    if CUES.search(folded):
        return True
    if _has_marks(turn):
        return bool(STRICT.search((turn or "").lower()))
    return bool(BARE.search(folded))
