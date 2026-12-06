"""The forges a repo of a project lives on, as one interface (Strategy): GitHub and GitLab, each a ``Forge`` whose
attributes say what the hub does with a change, a repo or a merge there, so that a caller asks the forge instead of
comparing its name.

``name`` is the value the column curator_changes.forge holds (``forge_named`` finds the forge of it); ``forge_of``
finds the forge that hosts an origin: GitHub for one on github.com, else GitLab when ``project_of`` names a project
of it (it names one for a github.com origin too, so GitHub is asked first). ``FORGES`` is the registry, by name.
Nothing here does I/O.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

from evo_agents.hub.credentials.core import github_repo
from evo_agents.hub.server.forge.models.github import Target
from evo_agents.hub.server.forge.models.gitlab import GitLabProject, project_of


class Forge(ABC):
    name: ClassVar[str]  # "github" or "gitlab", as curator_changes.forge holds it
    built_state: ClassVar[str]  # the state a Curator change takes once its Builder's plan is done
    request: ClassVar[str]  # what a change asks to merge there: "pull request" or "merge request"
    advanced_by_app: ClassVar[bool]  # the hub's job opens, reads and merges its changes' requests with its GitHub App
    waits_on_rulesets: ClassVar[bool]  # a Builder runs there once a ruleset of each repo keeps the Curator's App off
    pushes_with_git_secret: ClassVar[bool]  # a Builder pushes there with the owner's git secret the charter names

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
