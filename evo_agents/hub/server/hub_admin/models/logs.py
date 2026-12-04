"""The shapes and limits of GET /v1/admin/logs (``evo_agents.hub.server.hub_admin.routes.admin``): the lines of a hub
service's log files (``evo_agents.hub.log_files``)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

LogService = Literal["api", "worker", "worker-kg", "deliver", "plugins"]  # evo_agents.hub.log_files.SERVICES
SINCE = r"^[1-9][0-9]{0,5}[smhd]$"  # a duration: 30m, 72h, 7d
DEFAULT_SINCE = "72h"
MAX_SINCE_DAYS = 14  # the files keep no more (evo_agents.hub.log_files.DAYS)
DEFAULT_LIMIT = 1000
MAX_LIMIT = 10000
MAX_GREP = 200  # characters of the text searched for


class LogLine(BaseModel):
    at: datetime | None = Field(description="when it was logged; null for a line without a time")
    service: str
    process: str = Field(description="the process that wrote it, <host>-<pid>: a container's host name is its own")
    text: str = Field(description="the JSON line as written, secrets masked")


class LogLines(BaseModel):
    lines: list[LogLine] = Field(description="the newest lines that match, oldest first")
    truncated: bool = Field(description="older lines that match were left out for the limit")
