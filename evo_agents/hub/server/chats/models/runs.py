"""Chat runs (``chats.service.runs``): what one mention asks, the agent's message a person's answers, what the hub
needs of a chat run, and what a run that goes on in a session copies of the run before."""

from __future__ import annotations

from dataclasses import dataclass

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.chats.models.access import ChatAccess
from evo_agents.hub.server.chats.models.route import Route
from evo_agents.hub.server.profile_store import Profile


@dataclass(frozen=True)
class Answered:
    message_id: int
    profile_id: int | None
    author: str
    body: str
    label: list
    run_id: int | None


@dataclass(frozen=True)
class Hand:
    chat: ChatAccess
    message_id: int
    root_id: int
    profile: Profile
    dispatcher_id: int
    dispatcher: str
    via: str
    hop: int
    author: str
    body: str
    route: Route | None = None
    on_worker: int | None = None
    answers: Answered | None = None
    priority: str = runs.DEFAULT_PRIORITY
    asker_run_id: int | None = None

    @property
    def owner_id(self) -> int:
        return self.route.user_id if self.route is not None else self.dispatcher_id

    @property
    def owner(self) -> str:
        return self.route.login if self.route is not None else self.dispatcher

    @property
    def run_via(self) -> str:
        return "machine" if self.route is not None else self.via


CONTINUED = ("kind", "project_id", "title", "mode", "approval", "repos", "branch", "model", "chat_id")
CONTINUED += ("profile_id", "profile_version", "session_id", "runtime", "principal_id", "autonomy")
CONTINUED += ("gateway_provider", "priority")
CONTINUED += ("spawned_by_run_id", "spawned_wait_id")

MISSED_MESSAGES = 5


@dataclass(frozen=True)
class ChatRun:
    run_id: int
    chat_id: int
    message_id: int
    root_id: int
    profile_id: int
    dispatcher_id: int
    dispatcher: str
    via: str
    hop: int
    error: str | None
    dispatched_by: int
    failure_cause: str | None = None
