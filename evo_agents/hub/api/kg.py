"""The base the clients of a project's graph share: :class:`KgCollection`, one collection of ``/v1/kg/<project>``
with the call variants the ``hub kg`` commands and the graph's sync ask with (a timeout, characters a part keeps,
a body sent only when there is one), and :func:`asked`, a call with only the arguments given.

Its collections are the gateways the ``hub kg`` commands and ``kg serve`` ask: :class:`Builds`, :class:`Sources`,
:class:`InitRuns`, :class:`AnswerJobs`, :class:`Uploads`, and :class:`GraphHealth`, the measures of the graph the
Curator takes (/v1/projects/{project}/curator/kg-health). What takes waiting or sending in parts runs in
``evo_agents.hub.kg.client.routes``.
"""

from __future__ import annotations

from typing import Any, ClassVar

from evo_agents.hub.api.resource import KgResource
from evo_agents.hub.api.routes import quoted

ANSWER_PAGE = 1000  # lines of one read of a job's answers
ANSWER_LINE = ("id", "question", "answer", "evidence", "model", "input_tokens", "output_tokens")


def asked(hub: Any, method: str, path: str, body: dict | None = None, timeout: float | None = None) -> Any:
    """``hub.call`` with the body and the timeout only when there are any."""
    if body is None:
        return hub.call(method, path) if timeout is None else hub.call(method, path, timeout=timeout)
    return hub.call(method, path, body) if timeout is None else hub.call(method, path, body, timeout=timeout)


class KgCollection(KgResource):
    """One collection of a project's graph on the hub (Gateway): ``/v1/kg/<project>/<collection>/<part>...?<query>``.

    ``call`` sends the body only when there is one, unless ``body_always`` (the ``hub kg`` commands' resources pass
    ``None`` as they always have), and the timeout only when one is given."""

    body_always: ClassVar[bool] = False

    def call(
        self,
        method: str,
        *parts: Any,
        body: Any = None,
        timeout: float | None = None,
        safe: str = "",
        **query: Any,
    ) -> Any:
        path = self.path(*parts, safe=safe, **query)
        if body is None and self.body_always:
            return (
                self.hub.call(method, path, None)
                if timeout is None
                else self.hub.call(method, path, None, timeout=timeout)
            )
        return asked(self.hub, method, path, body, timeout)

    def web(self, *parts: Any) -> str:
        """The page of the hub that shows the project's graph, or ``parts`` below it."""
        return f"{self.hub.url}/p" + quoted(self.project) + "/kg" + "".join(f"/{part}" for part in parts)


class Builds(KgCollection):
    """GET and POST /v1/kg/{p}/builds: a project's builds and the jobs still queued; a build queued."""

    collection = "builds"

    def list(self, limit: int) -> dict:
        return self.call("GET", limit=limit)

    def queue(self) -> dict:
        return self.call("POST")


class Sources(KgCollection):
    """DELETE /v1/kg/{p}/sources/{source}: every run of a source taken off the hub, a build queued without it."""

    collection = "sources"

    def forget(self, sources: list[str]) -> list[dict]:
        """Each of ``sources`` taken off in order: what the hub answered for each."""
        return [self.call("DELETE", source) for source in sources]


class GraphHealth(KgCollection):
    """GET /v1/projects/{p}/curator/kg-health: the health of a project's graph over time, as the hub measures it."""

    base = "projects"
    collection = "curator/kg-health"

    def measures(self, limit: int) -> dict:
        return self.call("GET", limit=limit)


class InitRuns(KgCollection):
    """The kg_init runs (under /v1/kg/{p}/init) of a project, in which the Curator configures its graph."""

    collection = "init"

    def list(self, limit: int) -> dict:
        return self.call("GET", limit=limit)

    def start(self) -> dict:
        """A kg_init run asked for, or the one in flight."""
        return self.call("POST", body={})

    def decide(self, run: int, decision: dict) -> dict:
        return self.call("POST", int(run), "decision", body={"decision": decision})

    def send_questions(self, run: int, questions: list) -> dict:
        return self.call("POST", int(run), "questions", body={"questions": questions})


class AnswerJobs(KgCollection):
    """The jobs (under /v1/kg/{p}/answers) that ask a file of questions of the graph, and their answers."""

    collection = "answers"

    def ask(self, questions: list, batch: int) -> dict:
        return self.call("POST", body={"questions": questions, "batch": batch}) or {}

    def get(self, job_id: int) -> dict:
        return self.call("GET", job_id) or {}

    def list(self, limit: int) -> dict:
        return self.call("GET", limit=limit) or {}

    def stop(self, job_id: int) -> dict:
        return self.call("POST", job_id, "stop") or {}

    def reply(self, job_id: int, answers: list) -> dict:
        return self.call("POST", job_id, "replies", body={"answers": answers}) or {}

    def answers(self, job_id: int, ids: dict | None = None) -> list[dict]:
        """The job's answers in the file's order, as answers.jsonl holds them; ``ids`` gives back the ids of the file
        (an integer id stays one)."""
        out: list[dict] = []
        offset = 0
        while True:
            found = self.call("GET", job_id, "lines", offset=offset, limit=ANSWER_PAGE) or {}
            for item in found["lines"]:
                line = {key: item[key] for key in ANSWER_LINE}
                line["id"] = (ids or {}).get(item["id"], item["id"])
                if item.get("error"):
                    line["error"] = item["error"]
                out.append(line)
            offset += len(found["lines"])
            if not found["lines"] or offset >= found["total"]:
                return out


class Uploads(KgCollection):
    """The archives (under /v1/kg/{p}/uploads) sent as sources of the graph, and the flow that follows each; the
    client's ``evo_agents.hub.kg.client.routes.send`` sends one in parts through them."""

    collection = "uploads"

    def list(self, limit: int) -> dict:
        return self.call("GET", limit=limit) or {}

    def pipeline(self, upload_id: int) -> dict:
        return self.call("GET", upload_id, "pipeline") or {}

    def start(self, ask: dict) -> dict:
        """An upload started, or the one of the same archive resumed: its id, part size, parts and those done."""
        return self.call("POST", body=ask)

    def parts(self, upload_id: int, numbers: list[int]) -> list[dict]:
        """A presigned URL for each part of ``numbers``, with its number and size."""
        return self.call("POST", upload_id, "parts", body={"numbers": numbers})["parts"]

    def complete(self, upload_id: int) -> dict:
        """The hub's answer once it joined the parts."""
        return self.call("POST", upload_id, "complete", body={}) or {}
