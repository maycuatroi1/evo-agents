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
    if body is None:
        return hub.call(method, path) if timeout is None else hub.call(method, path, timeout=timeout)
    return hub.call(method, path, body) if timeout is None else hub.call(method, path, body, timeout=timeout)


class KgCollection(KgResource):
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
        return f"{self.hub.url}/p" + quoted(self.project) + "/kg" + "".join(f"/{part}" for part in parts)


class Builds(KgCollection):
    collection = "builds"

    def list(self, limit: int) -> dict:
        return self.call("GET", limit=limit)

    def queue(self) -> dict:
        return self.call("POST")


class Sources(KgCollection):
    collection = "sources"

    def forget(self, sources: list[str]) -> list[dict]:
        return [self.call("DELETE", source) for source in sources]


class GraphHealth(KgCollection):
    base = "projects"
    collection = "curator/kg-health"

    def measures(self, limit: int) -> dict:
        return self.call("GET", limit=limit)


class InitRuns(KgCollection):
    collection = "init"

    def list(self, limit: int) -> dict:
        return self.call("GET", limit=limit)

    def start(self) -> dict:
        return self.call("POST", body={})

    def decide(self, run: int, decision: dict) -> dict:
        return self.call("POST", int(run), "decision", body={"decision": decision})

    def send_questions(self, run: int, questions: list) -> dict:
        return self.call("POST", int(run), "questions", body={"questions": questions})


class AnswerJobs(KgCollection):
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
    collection = "uploads"

    def list(self, limit: int) -> dict:
        return self.call("GET", limit=limit) or {}

    def pipeline(self, upload_id: int) -> dict:
        return self.call("GET", upload_id, "pipeline") or {}

    def start(self, ask: dict) -> dict:
        return self.call("POST", body=ask)

    def parts(self, upload_id: int, numbers: list[int]) -> list[dict]:
        return self.call("POST", upload_id, "parts", body={"numbers": numbers})["parts"]

    def complete(self, upload_id: int) -> dict:
        return self.call("POST", upload_id, "complete", body={}) or {}
