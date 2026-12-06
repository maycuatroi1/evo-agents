"""The worker protocol's routes on the hub (/v1/worker/*, docs/workers.md) and the routes of a run a member's
CLI asks too."""

from __future__ import annotations

from typing import Any

from evo_agents.hub.api.resource import Resource


class WorkerRoutes(Resource):
    base = "worker"


class WorkerRun(Resource):
    base = "worker/runs"

    def __init__(self, hub: Any, run_id: int):
        super().__init__(hub, int(run_id))
        self.run_id = int(run_id)


class WorkerKg(Resource):
    base = "worker/kg"
