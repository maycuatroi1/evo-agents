"""The Notifier every module tells a member something through."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import bus, jobs
from evo_agents.hub.plugin import events as plugin_events
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.notifications.models import TITLE_CHARS
from evo_agents.hub.server.notifications.repository import outbox
from evo_agents.hub.server.notifications.service import channel_tiers
from evo_agents.hub.server.push import repository as push_repository
from evo_agents.hub.server.push.service import tiers


class Notifier:
    def run_link(self, project: str, run_id: int) -> str:
        return f"/p/{project}/runs/{run_id}"

    def decision_link(self, decision_id: int) -> str:
        return f"/inbox?decision={decision_id}"

    def one_line(self, text: str, limit: int = TITLE_CHARS) -> str:
        line = " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())
        if len(line) <= limit:
            return line
        return line[: limit - 3].rstrip() + "..."

    def body(self, text: str | None) -> str | None:
        if text is None or not text.strip():
            return None
        return runs.clip(text, runs.MAX_NOTICE_BODY_BYTES)

    async def notify(
        self,
        conn: AsyncConnection,
        *,
        user_id: int,
        kind: str,
        title: str,
        body: str | None = None,
        notice_kind: str | None = None,
        project_id: int | None = None,
        run_id: int | None = None,
        decision_id: int | None = None,
        details: dict | None = None,
        link: str | None = None,
        proposal_id: int | None = None,
    ) -> int:
        if kind not in runs.NOTIFICATION_KINDS:
            raise ValueError(f"{kind!r} is not a kind of notification")
        report = runs.report_only(kind, notice_kind, details)
        notification_id = await outbox.store(
            conn,
            user_id=user_id,
            kind=kind,
            notice_kind=notice_kind,
            project_id=project_id,
            run_id=run_id,
            decision_id=decision_id,
            proposal_id=proposal_id,
            title=self.one_line(title) or kind,
            body=self.body(body),
            details=details,
            link=link,
            report=report,
        )
        routed = await channel_tiers.routing(
            conn,
            user_id=user_id,
            kind=kind,
            notice_kind=notice_kind,
            project_id=project_id,
            decision_id=decision_id,
            details=details,
        )
        await outbox.add_deliveries(conn, notification_id, routed.channels, routed.wait)
        tier = {"notice_kind": notice_kind, "run_id": run_id, "decision_id": decision_id, "details": details}
        if routed.push and await tiers.interrupts(conn, user_id=user_id, kind=kind, **tier):
            await push_repository.add_device_deliveries(conn, notification_id, user_id)
        await plugin_events.emit_notification(conn, notification_id, project_id)
        await bus.soon(jobs.DELIVER_NOTIFICATIONS, conn)
        return notification_id


NOTIFIER = Notifier()
