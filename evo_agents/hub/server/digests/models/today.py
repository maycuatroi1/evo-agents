"""What the summary push of Today (``digests.service.today``) sends and when: who is away, and the notice."""

from __future__ import annotations

from datetime import timedelta

AWAY = timedelta(hours=8)
NOTICE = "today"
TITLE = "Today on the hub"
TODAY = "/today"
