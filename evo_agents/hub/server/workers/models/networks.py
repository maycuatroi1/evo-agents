"""The shapes of a project's networks (``evo_agents.hub.server.workers.routes.networks``): the names and targets they
take, and what the routes answer."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import Path as PathParam
from pydantic import BaseModel, Field, field_validator

from evo_agents.hub.runs import core as runs

NetworkName = Annotated[str, PathParam(pattern=runs.NETWORK_NAME)]
Target = Annotated[str, Field(pattern=runs.NETWORK_TARGET, description="host:port, such as git.northwind.test:443")]


def port_of(target: str) -> int:
    """The port of a host:port target."""
    return int(target.rsplit(":", 1)[1])


class NetworkWrite(BaseModel):
    """PUT /v1/projects/{project}/networks/{name}: the network as it is to be, all of it."""

    targets: list[Target] = Field(
        min_length=1,
        max_length=runs.MAX_NETWORK_TARGETS,
        description="the host:port a worker's daemon connects to with TCP to know it reaches the network; every one "
        "must answer for the worker to have the label net=<name>",
    )
    default: bool = Field(False, description="every run of the project needs the network")

    @field_validator("targets")
    @classmethod
    def _ports(cls, targets: list[str]) -> list[str]:
        for target in targets:
            if not 1 <= port_of(target) <= 65535:
                raise ValueError(f"{target}: a port is 1 to 65535")
        return list(dict.fromkeys(targets))


class NetworkOut(BaseModel):
    name: str
    targets: list[str]
    default: bool = Field(description="every run of the project needs the network")
    label: str = Field(description="the label a worker that reaches the network has: net=<name>")
    updated_by: str | None = None
    updated_at: datetime


class NetworksOut(BaseModel):
    project: str
    networks: list[NetworkOut] = Field(description="by name")
    can_change: bool = Field(description="the caller holds the admin role of the project")


class NetworkDeleted(BaseModel):
    project: str
    deleted: str
