"""The forges a repo lives on, GitHub and GitLab, behind one interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

from evo_agents.hub.credentials.core import github_repo
from evo_agents.hub.server.forge.models.github import Target
from evo_agents.hub.server.forge.models.gitlab import GitLabProject, project_of


class Forge(ABC):
    name: ClassVar[str]
    built_state: ClassVar[str]
    request: ClassVar[str]
    advanced_by_app: ClassVar[bool]
    waits_on_rulesets: ClassVar[bool]
    pushes_with_git_secret: ClassVar[bool]

    @abstractmethod
    def hosts(self, origin: str | None) -> bool: ...

    @abstractmethod
    def loop_reads(self, origin: str, repo: str, by_hand: frozenset[str]) -> bool: ...

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"


class GitHubForge(Forge):
    name = "github"
    built_state = "pr_pending"
    request = "pull request"
    advanced_by_app = True
    waits_on_rulesets = True
    pushes_with_git_secret = False

    def target(self, origin: str | None) -> Target | None:
        found = github_repo(origin) if origin else None
        return Target(*found) if found else None

    def hosts(self, origin: str | None) -> bool:
        return self.target(origin) is not None

    def loop_reads(self, origin: str, repo: str, by_hand: frozenset[str]) -> bool:
        return self.hosts(origin)


class GitLabForge(Forge):
    name = "gitlab"
    built_state = "judge_pending"
    request = "merge request"
    advanced_by_app = False
    waits_on_rulesets = False
    pushes_with_git_secret = True

    def project(self, origin: str | None) -> GitLabProject | None:
        return project_of(origin) if origin else None

    def hosts(self, origin: str | None) -> bool:
        return self.project(origin) is not None

    def loop_reads(self, origin: str, repo: str, by_hand: frozenset[str]) -> bool:
        return self.hosts(origin) and repo in by_hand


GITHUB = GitHubForge()
GITLAB = GitLabForge()
FORGES: dict[str, Forge] = {forge.name: forge for forge in (GITHUB, GITLAB)}


def forge_named(name: str | None) -> Forge | None:
    return FORGES.get(name) if name else None


def forge_of(origin: str | None) -> Forge | None:
    if GITHUB.hosts(origin):
        return GITHUB
    return GITLAB if GITLAB.hosts(origin) else None


def github_target(origin: str | None) -> Target | None:
    return GITHUB.target(origin)


def built_state_of(name: str | None) -> str:
    return (forge_named(name) or GITLAB).built_state
