"""Where the chat runs of an agent go when its agent type says so (``docs/plugins.md``, Agent types): the values of
``chat_runs`` and the member a profile's chat runs go to (``Route``); ``chats.service.route`` reads them.
"""

from __future__ import annotations

from dataclasses import dataclass

RUN_AS = "run_as"
MENTIONER = "mentioner"
CHAT_RUNS = (MENTIONER, RUN_AS)


@dataclass(frozen=True)
class Route:
    agent_type: str
    user_id: int
    login: str


def chat_runs_of(manifest: dict, name: str) -> str:
    for item in (manifest.get("contributes") or {}).get("agent_types") or ():
        if item.get("name") == name:
            return item.get("chat_runs") or MENTIONER
    return MENTIONER
