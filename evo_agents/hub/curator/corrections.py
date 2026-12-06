"""Whether a turn of a person corrects the agent, found by cues in English and Vietnamese, without a model.
docs/curator.md, "The lens corrections", has the design."""

from __future__ import annotations

import re
import unicodedata

_START = r"^\W*"


def fold(text: str) -> str:
    lowered = (text or "").lower().replace("đ", "d")
    bare = "".join(ch for ch in unicodedata.normalize("NFD", lowered) if unicodedata.category(ch) != "Mn")
    return " ".join(bare.split())


def _has_marks(text: str) -> bool:
    lowered = (text or "").lower()
    return "đ" in lowered or any(unicodedata.category(ch) == "Mn" for ch in unicodedata.normalize("NFD", lowered))


CUES = re.compile(
    "|".join(
        (
            _START + r"(?:no|nope|wrong|stop|again|khong|ko|sai|chua dung|chua|thoi)\b",
            _START + r"(?:that'?s|this is|it'?s) not\b",
            r"\bnot what i\b",
            r"\b(?:khong|ko) phai\b",
            r"\bi (?:already )?(?:said|told you|asked)\b",
            r"\bas i said\b",
            r"\b(?:da|toi da|anh da|minh da|em da) (?:noi|bao|dan|nhac)\b",
            r"\b(?:toi|anh|minh|chi) bao (?:roi|may lan|bao nhieu lan)\b",
            r"\bnhac (?:may|bao nhieu|hoai|mai)\b",
            r"\bphai nhac\b",
            r"\bbao (?:may|bao nhieu) lan\b",
            r"\bagain\b",
            r"\byou (?:forgot|missed|keep)\b",
            r"\b(?:lai|van) (?:quen|con|them|sai|viet|dung|bi)\b",
            r"\bquen (?:day|push|chay|test|ghi|cap nhat)\b",
            r"\blai .{1,40} (?:nua|nua a|nua roi)\b",
            r"\bnhu lan truoc\b",
            r"\b(?:don'?t|do not|never|stop)\b",
            r"\bshould(?: not|n'?t)? have\b",
            r"\bthis should\b",
            r"\binstead\b",
            r"\b(?:ko|khong) can\b",
            r"\bphai (?:viet|dung|chay|tach|la)\b.*\b(?:chu|ma)\b",
            r"\bchu (?:khong phai|khong)\b",
            r"\bwhy (?:did|do|are|would) you\b",
            r"\b(?:sao|tai sao|vi sao) (?:lai|em lai|anh lai)\b",
            r"\btoo (?:long|verbose|many)\b",
            r"\bai slop\b",
            r"\bslop\b",
            r"\b(?:dai|lang nhang|dai dong) (?:qua|vay|the)\b",
            r"\bqua dai\b",
        )
    )
)
STRICT = re.compile(r"\bđừng\b|\bkhông\b.{0,30}\bđâu\b|\bkìa\b|\bchứ\b")
BARE = re.compile(r"\bdung (?:de|lam|viet|dua|tao|them|in|push|merge|hoi|sua|xoa|doi|goi|chay|bao|noi|mo|co|nua)\b")
NOT_CORRECTION = re.compile(
    _START + r"(?:khong sao|ko sao|khong can gap|no rush|no problem|no worries|not yet|not now)\b"
)


def is_correction(turn: str) -> bool:
    folded = fold(turn)
    if not folded or NOT_CORRECTION.search(folded):
        return False
    if CUES.search(folded):
        return True
    if _has_marks(turn):
        return bool(STRICT.search((turn or "").lower()))
    return bool(BARE.search(folded))
