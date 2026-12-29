"""Titles and tool annotations of the hub's own MCP tools: the one place that classifies them."""

from __future__ import annotations

READ_ONLY = {
    "kg_search": "Search the knowledge graph",
    "kg_context": "Read a knowledge graph neighbourhood",
    "kg_node": "Read a knowledge graph node",
    "kg_status": "Read the knowledge graph status",
    "kg_more": "Page through a knowledge graph answer",
    "kg_path": "Trace a path in the knowledge graph",
    "kg_impact": "List what a change impacts",
    "memory_search": "Search memories",
    "memory_get": "Read a memory",
    "plan_list": "List plans",
    "plan_show": "Read a plan",
    "plan_handoff": "Build a plan handoff",
    "problem_list": "List problems",
    "problem_show": "Read a problem",
    "problem_evidence": "Read the evidence of a problem",
    "rule_list": "List rules",
    "rule_show": "Read a rule",
    "opportunity_list": "List opportunities",
    "opportunity_show": "Read an opportunity",
    "opportunity_evidence": "Read the evidence of an opportunity",
    "intake_list": "List intakes",
    "intake_show": "Read an intake",
    "skill_list": "List skills",
    "hub_projects": "List hub projects",
    "run_tool_stats": "Read tool call statistics of runs",
    "curator_figures": "Read the Curator's night figures",
    "digest_list": "List session digests",
    "digest_show": "Read a session digest",
    "run_events": "Read the events of a run",
    "decision_list": "List decisions",
    "curator_replay": "Read the replay suite",
    "curator_probe_report": "Read the weekly probe report",
    "curator_evolve": "Read harness evolutions",
    "history_sessions": "List sessions and runs",
    "history_search": "Search the project history",
    "transcript_lines": "Read transcript lines",
    "history_clusters": "List history clusters",
    "curator_findings": "Read Curator findings",
    "curator_playbook": "Read the Curator playbook",
    "chat_message": "Read a chat message",
    "chat_thread": "Read a chat thread",
}

WRITERS = {
    "memory_write": ("Write a memory", True, True, False),
    "plan_step": ("Set the status of a plan step", True, True, False),
    "plan_complete": ("Complete a plan", True, False, False),
    "rule_propose": ("Propose a rule", False, False, False),
    "kg_propose": ("Propose a knowledge graph decision", False, False, False),
    "kg_optimize": ("Start or read a knowledge graph optimize run", False, False, False),
    "ask_member": ("Ask the person of the session a question", False, False, True),
}

WRITE_DEFAULT = {
    "readOnlyHint": False,
    "destructiveHint": True,
    "idempotentHint": False,
    "openWorldHint": True,
}


def hints(name: str) -> tuple[str, dict[str, bool]]:
    if name in READ_ONLY:
        found = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
        return READ_ONLY[name], found
    if name in WRITERS:
        title, destructive, idempotent, open_world = WRITERS[name]
        found = {
            "readOnlyHint": False,
            "destructiveHint": destructive,
            "idempotentHint": idempotent,
            "openWorldHint": open_world,
        }
        return title, found
    return name, dict(WRITE_DEFAULT)


def annotated(tool: dict) -> dict:
    title, found = hints(tool["name"])
    return {**tool, "title": tool.get("title") or title, "annotations": {**found, **tool.get("annotations", {})}}
