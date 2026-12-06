"""What a push notification carries, the same for every sender (Web Push, APNs, FCM)."""

from __future__ import annotations

import json

from evo_agents.hub import telegram

MAX_PAYLOAD_BYTES = 3072
BODY_CHARS = 300
KIND_WORDS = {"decision": "Decision needed", "proposal": "Proposal to review"}
NOTICE = "Notice"
SUMMARY_NOTICES = ("today",)
FALLBACK_LINK = "/inbox"
TEST_KIND = "test"
TEST_TITLE = "Test notification"
TEST_BODY = "Push notifications from the hub reach this device."
TEST_LINK = "/settings/notifications"
ELLIPSIS = "..."


def kind_words(kind: str, notice_kind: str | None) -> str:
    if kind in KIND_WORDS:
        return KIND_WORDS[kind]
    return telegram.NOTICE_WORDS.get(notice_kind or "", NOTICE)


def tag(notification_id: int) -> str:
    return f"evo-notification-{notification_id}"


def _clip(text: str, limit: int) -> str:
    if len(text.encode()) <= limit:
        return text
    room = max(0, limit - len(ELLIPSIS))
    return text.encode()[:room].decode(errors="ignore").rstrip() + ELLIPSIS


def size(payload: dict) -> int:
    return len(encoded(payload))


def encoded(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()


def fit(payload: dict, limit: int = MAX_PAYLOAD_BYTES) -> dict:
    fitted = dict(payload)
    for key in ("body", "title"):
        over = size(fitted) - limit
        if over > 0 and fitted.get(key):
            fitted[key] = _clip(fitted[key], max(0, len(fitted[key].encode()) - over))
    return fitted


def _recommended(options) -> str | None:
    for option in options or []:
        if isinstance(option, dict) and option.get("recommended") and isinstance(option.get("label"), str):
            return option["label"]
    return None


def _details(notification, words: str, decision) -> str:
    kind, project = notification.kind, notification.project
    if notification.notice_kind in SUMMARY_NOTICES and isinstance(getattr(notification, "body", None), str):
        return _clip(" ".join(notification.body.split()), BODY_CHARS) or words
    if kind == "decision" and isinstance(decision, dict) and isinstance(decision.get("question"), str):
        body = _clip(" ".join(decision["question"].split()), BODY_CHARS)
        label = _recommended(decision.get("options"))
        return body + (f"\nRecommended: {label}" if label else "")
    return f"{words} in {project}" if project else words


def payload(notification, public_url: str | None) -> dict:
    extra = notification.extra or {}
    words = kind_words(notification.kind, notification.notice_kind)
    project = notification.project
    link = notification.link or FALLBACK_LINK
    shown = {
        "title": words,
        "body": project,
        "url": telegram.web_url(public_url, link) or link,
        "tag": tag(notification.id),
        "kind": notification.kind,
        "project": project,
    }
    if extra.get("restricted") is False and not extra.get("hide_details"):
        shown["title"] = notification.title or words
        shown["body"] = _details(notification, words, extra.get("decision"))
    return fit(shown)


def trial_payload(public_url: str | None) -> dict:
    shown = {
        "title": TEST_TITLE,
        "body": TEST_BODY,
        "url": telegram.web_url(public_url, TEST_LINK) or TEST_LINK,
        "tag": "evo-test",
        "kind": TEST_KIND,
        "project": None,
    }
    return fit(shown)
