"""The infrastructure every package of evo-agents shares: git run in a directory, files replaced whole and JSON files,
retry policies, locks on files, process groups, ISO times and text cut to a length (docs/structure.md, section Shared
infrastructure).

Standard library only, and it imports no other package of evo_agents, so the CLI, the worker, the hub, the
knowledge graph and the plugins use it alike.
"""

from evo_agents.infra.files import PRIVATE, PRIVATE_DIR, JsonFile, fsync_dir, replace, write_atomic, write_private
from evo_agents.infra.git import Git, GitError, GitFailed, GitResult, GitTimeout, GitUnavailable
from evo_agents.infra.lock import FileLock, try_lock, wait_lock
from evo_agents.infra.process import ProcessGroup
from evo_agents.infra.retry import Backoff, Delays, Exponential, Fixed, RetryPolicy, Steps
from evo_agents.infra.text import one_line, shorten
from evo_agents.infra.times import instant

__all__ = [
    "PRIVATE",
    "PRIVATE_DIR",
    "Backoff",
    "Delays",
    "Exponential",
    "FileLock",
    "Fixed",
    "Git",
    "GitError",
    "GitFailed",
    "GitResult",
    "GitTimeout",
    "GitUnavailable",
    "JsonFile",
    "ProcessGroup",
    "RetryPolicy",
    "Steps",
    "fsync_dir",
    "instant",
    "one_line",
    "replace",
    "shorten",
    "try_lock",
    "wait_lock",
    "write_atomic",
    "write_private",
]
