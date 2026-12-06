"""The errors and the findings of the hub's own calls to GitHub (``service.pulls``)."""

from __future__ import annotations

from dataclasses import dataclass, field

from evo_agents.hub.server.forge.models.github import GitHubRefused


class Refused(GitHubRefused):
    def __init__(self, text: str, status: int | None = None, errors: list[dict] | None = None):
        super().__init__(text)
        self.status = status
        self.errors = errors or []


class Truncated(GitHubRefused):
    pass


@dataclass(frozen=True)
class RulesetCheck:
    protected: bool
    default_branch: str | None
    reason: str
    rulesets: list[dict] = field(default_factory=list)  # each {id, enforcement, can_bypass}
    required_checks: list[dict] = field(default_factory=list)  # each {context, integration_id}
