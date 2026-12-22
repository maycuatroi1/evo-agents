"""The shape of GET /v1/projects/{project}/repo-access (``routes.repo_access``): whether the hub's GitHub App would
give a run of the caller a token for each repo of the project, and why not; never a token."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

REPO_ACCESS_STATES = ("covered", "missing", "permission", "unknown", "not_github", "no_app")


class RepoAccess(BaseModel):
    repo: str
    origin: str | None
    github: str | None = Field(description="owner/name on GitHub; null when the origin is not a GitHub repository")
    state: Literal[REPO_ACCESS_STATES] = Field(  # pyright: ignore[reportInvalidTypeForm]
        description=(
            "covered: the App gives a run of yours a token for it; missing: the App is not installed on it; "
            "permission: the App lacks a permission there, its installation is suspended, or you cannot push to it; "
            "unknown: GitHub did not answer, ask again; not_github: no GitHub origin, the App plays no part; "
            "no_app: this hub has no GitHub App"
        )
    )
    reason: str | None = Field(description="why it is not covered, as a run would be told; null when covered")


class RepoAccessCheck(BaseModel):
    project: str
    login: str = Field(description="whose push access was checked: the caller's")
    repos: list[RepoAccess]
