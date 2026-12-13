"""The gateway to the hub's /v1/org routes."""

from __future__ import annotations

from typing import cast
from urllib.parse import quote

from evo_agents.hub.cli.base import HubRoutes, call_object


class OrgChart(HubRoutes):
    base = "org"

    def chart(self, sandbox: bool = False) -> dict:
        return call_object(self.hub, "GET", self.path + ("?sandbox=true" if sandbox else ""))

    def create_unit(self, body: dict) -> dict:
        return call_object(self.hub, "POST", f"{self.path}/units", body)

    def edit_unit(self, slug: str, body: dict) -> dict:
        return call_object(self.hub, "PATCH", self.unit_path(slug), body)

    def archive_unit(self, slug: str) -> dict:
        return call_object(self.hub, "POST", f"{self.unit_path(slug)}/archive")

    def unit_path(self, slug: str) -> str:
        return f"{self.path}/units/{quote(slug, safe='')}"

    def add_seat(self, body: dict) -> dict:
        return call_object(self.hub, "POST", f"{self.path}/seats", body)

    def edit_seat(self, seat_id: int, body: dict) -> dict:
        return call_object(self.hub, "PATCH", f"{self.path}/seats/{seat_id}", body)

    def end_seat(self, seat_id: int) -> dict:
        return call_object(self.hub, "POST", f"{self.path}/seats/{seat_id}/end")

    def sandbox_seat(self, seat_id: int, off: bool) -> dict:
        return call_object(self.hub, "PUT", f"{self.path}/seats/{seat_id}/sandbox", {"sandboxed": not off})

    def workers(self) -> list[dict]:
        return cast("list[dict]", self.hub.call("GET", f"{self.path}/workers"))

    def share(self, worker_id: int, unit: str) -> dict:
        return call_object(self.hub, "PUT", self.worker_unit_path(worker_id, unit))

    def unshare(self, worker_id: int, unit: str) -> dict:
        return call_object(self.hub, "DELETE", self.worker_unit_path(worker_id, unit))

    def worker_unit_path(self, worker_id: int, unit: str) -> str:
        return f"{self.path}/workers/{worker_id}/units/{quote(unit, safe='')}"
