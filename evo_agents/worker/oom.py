"""Makes the kernel's OOM killer take a command of the agent before the agent's CLI."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

SCORE = 700  # above the unit's OOMScoreAdjust that the CLI has, below what a process may raise itself to
ADJ = Path("/proc/self/oom_score_adj")
VARIABLE = "BASH_ENV"
PREVIOUS = "EVO_PREVIOUS_BASH_ENV"
FILE = Path("oom") / "bash_env.sh"
SCRIPT = f"""# evo-agents worker (evo_agents/worker/oom.py): a command of the run's agent, and what it starts, goes before the
# agent's CLI when the machine runs out of memory.
if [ -w /proc/self/oom_score_adj ] && read -r evo_adj < /proc/self/oom_score_adj && [ "$evo_adj" -lt {SCORE} ]; then
    echo {SCORE} > /proc/self/oom_score_adj 2>/dev/null
fi
unset evo_adj
if [ -n "${{{PREVIOUS}:-}}" ] && [ -r "${PREVIOUS}" ]; then . "${PREVIOUS}"; fi
"""


def script(root: Path) -> Path:
    path = Path(root) / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.read_text(encoding="utf-8") != SCRIPT:
        path.write_text(SCRIPT, encoding="utf-8")
    return path


def agent_env(env: Mapping[str, str], root: Path, *, adj: Path = ADJ) -> dict[str, str]:
    if not adj.exists():
        return {}
    path = script(root)
    found = {VARIABLE: str(path)}
    previous = env.get(VARIABLE)
    if previous and previous != str(path):
        found[PREVIOUS] = previous
    return found
