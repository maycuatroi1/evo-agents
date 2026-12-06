"""Who judges a change: the runtime and model of the Curator's Judge and of the Judges of the hub's merge queue."""

from __future__ import annotations

CODEX_SINK = "codex@"
CLAUDE_CODE = "claude-code"
SECOND_JUDGE_MODEL = "opus"


def codex_cleared(rules, label: dict | None) -> bool:
    stored = rules.stored(label) if label is not None else rules.top()
    if stored is None or not stored.projects <= {rules.name}:
        return False
    closed = getattr(rules, "_closed", set())
    for sink_id, clearance in rules.policy.sinks.items():
        if not str(sink_id).lower().startswith(CODEX_SINK) or sink_id in closed:
            continue
        if stored.level <= clearance.level and stored.location <= clearance.location:
            return True
    return False


def other_model(model: str | None) -> str:
    return "sonnet" if model is None or "opus" in model.lower() else "opus"


def judge_runtime(
    judge: dict, builder: dict, *, codex_allowed: bool, worker_runtimes: set[str] | frozenset[str]
) -> tuple[str, str | None, str]:
    wanted_model = judge.get("model")
    if codex_allowed and "codex" in worker_runtimes:
        model = wanted_model if judge.get("runtime") == "codex" else None
        return "codex", model, "the project's policy clears Codex for its label"
    why = (
        "the project's policy declares no sink for Codex that clears its label"
        if not codex_allowed
        else "the worker on duty has no Codex"
    )
    builder_model = builder.get("model")
    if builder.get("runtime", CLAUDE_CODE) == CLAUDE_CODE:
        chosen = wanted_model if judge.get("runtime") == CLAUDE_CODE else None
        if chosen is None or chosen == builder_model:
            chosen = other_model(builder_model)
        return CLAUDE_CODE, chosen, f"{why}: Claude Code with a model other than the Builder's"
    chosen = wanted_model if judge.get("runtime") == CLAUDE_CODE else None
    return CLAUDE_CODE, chosen, f"{why}: Claude Code, another runtime than the Builder's"


def merge_judge_model(
    policy_model: str | None, builder_model: str | None, *, built: bool, second: bool = False
) -> tuple[str | None, str]:
    if second:
        return SECOND_JUDGE_MODEL, "the second Judge of a merge request of high risk runs Opus"
    if policy_model and (not built or policy_model != builder_model):
        return policy_model, "the policy's judge.model"
    if not built:
        return None, "a person's merge request: the runtime's default model"
    return other_model(builder_model), "a Claude model other than the Builder's"
