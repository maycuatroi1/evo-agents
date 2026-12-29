from __future__ import annotations

import json
from datetime import timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

import psycopg
from sqlalchemy import func, insert, literal, null, select

from evo_agents.hub.migrate import migrate
from evo_agents.hub.server.collect import compute_figures
from evo_agents.hub.server.curator.service.shift import owner_access
from evo_agents.hub.sessions.facets import core as facets
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_curator import OWNER, PROJECT, user_id
from tests.hub.test_curator import night as night  # noqa: F401 (a fixture)
from tests.hub.test_migrate import ALL, move_to
from tests.hub.test_plan_runs import plan_body as fleet_body
from tests.hub.test_plan_runs import push
from tests.hub.test_review_runs import SESSION as DIGESTED
from tests.hub.test_review_runs import (
    digest_body,
    finding,
    held_review,
    proposed,
    push_digest,
    review,  # noqa: F401 (a fixture)
)
from tests.hub.test_runs import web_client  # noqa: F401 (a fixture)

SHIPPED = "shipped"
HEAVY = "0199a3c1-0000-7000-8000-00000000e001"
LIGHT = "0199a3c1-0000-7000-8000-00000000e002"
STOP = "evo-agents hub hook stop"
MCP_TOOL = "mcp__plugin_evo-hub_evo-hub__plan_show"
PLANLESS = {
    "kind": "browser",
    "repo": None,
    "step_key": None,
    "repos": [{"repo": "evo-agents", "branch": "main"}],
    "browser": True,
}
LOCAL = {
    "kind": "local",
    "repo": None,
    "step_key": None,
    "worker_id": None,
    "leased_at": None,
    "state": "ended",
    "machine": "mac",
    "cwd": "/work/evo",
    "claude_email": "a@example.com",
    "last_activity_at": func.now(),
}


def buckets(*pairs: tuple[int, int]) -> list[int]:
    found = [0] * (len(facets.BUCKETS_MS) + 1)
    for ms, n in pairs:
        found[facets.bucket(ms)] += n
    return found


def session_body(read: int, write: int, *, cost: float | None, peak: int, agents: int, hook_ms: int) -> dict:
    return {
        "messages": 20,
        "model": "claude-opus-5-5",
        "tools": [
            {"gen_ai.tool.name": "Bash", "calls": 4, "errors": 0, "output_chars": 8000, "timed": 4, "ms": 1200},
            {"gen_ai.tool.name": MCP_TOOL, "calls": 1, "errors": 0, "output_chars": 2000, "timed": 1, "ms": 200},
        ],
        "errors": [],
        "user_turns": [],
        "commands": [],
        "usage": {
            "input_tokens": 100,
            "output_tokens": 400,
            "cache_creation_input_tokens": write,
            "cache_read_input_tokens": read,
        },
        "cost_usd": cost,
        "context": {"first": 30_000, "peak": peak},
        "compactions": 1,
        "compaction": {"auto": 1, "largest_tokens": 160_000},
        "hooks": [
            {
                "hook": "Stop",
                "command": STOP,
                "runs": 2,
                "timed": 2,
                "ms": hook_ms,
                "max_ms": hook_ms,
                "buckets": buckets((hook_ms // 2, 2)),
                "failed": 0,
                "timed_out": 0,
            }
        ],
        "sources": {
            "always_loaded": agents + 400,
            "mcp_instructions": 1600,
            "skills": 8000,
            "hooks": 400,
            "skills_again": 2000,
            "skill_bodies": 1000,
        },
        "skills": [{"skill": "execute-plan", "calls": 1, "returned": 0, "chars": 1000}],
        "loaded": [
            {"path": "~/src/evo-agents/AGENTS.md", "type": "Project", "chars": agents, "loads": 1},
            {"path": "~/.claude/CLAUDE.md", "type": "User", "chars": 400, "loads": 1},
        ],
    }


def label_of(db) -> dict:
    d = tables.session_digests
    return sql(db, select(d.c.label).where(d.c.session_id == DIGESTED))[0][0]


def project_id(db) -> int:
    return sql(db, select(tables.projects.c.id).where(tables.projects.c.name == PROJECT))[0][0]


def add_facet(db, **values) -> None:
    base = {"project_id": project_id(db), "version": facets.FACET_VERSION, "summary": {}, "at": func.now()}
    sql(db, insert(tables.session_facets).values(**base, **values))


def ended_run(
    review, plan_id: str | None, usage: dict, body: dict | None = None, *, hours: int = 1, kind: str = "step", **fields
) -> int:
    db, r = review.db, tables.runs
    revision = sql(
        db, select(func.max(tables.plan_revisions.c.revision)).where(tables.plan_revisions.c.plan_id == plan_id)
    )
    values = {
        "worker_id": review.worker["id"],
        "leased_at": func.now() - timedelta(hours=hours + 1),
        "project_id": project_id(db),
        "plan_id": plan_id,
        "plan_revision": revision[0][0],
        "step_key": "2",
        "repo": "evo-agents",
        "kind": kind,
        "dispatched_by": user_id(db, OWNER),
        "requested_runtime": "claude-code",
        "runtime": "claude-code",
        "mode": "headless",
        "approval": "auto",
        "timeout_s": 600,
        "state": "done",
        "usage": usage,
        "started_at": func.now() - timedelta(hours=hours + 1),
        "finished_at": func.now() - timedelta(hours=hours),
    }
    run_id = sql(db, insert(r).values(**{**values, **fields}, event_seq=1).returning(r.c.id))[0][0]
    sql(db, insert(tables.run_events).values(run_id=run_id, seq=1, kind="system", body={"text": "queued"}))
    if body is not None:
        add_facet(db, kind="run", run_id=run_id, source="events", body=body)
    return run_id


@pytest.fixture
def busy(review):  # noqa: F811
    db, owner = review.db, review.headers["owner"]
    label = label_of(db)
    heavy = session_body(9000, 1000, cost=1.5, peak=150_000, agents=4000, hook_ms=3000)
    light = session_body(1000, 500, cost=None, peak=60_000, agents=4400, hook_ms=600)
    for session, body in ((HEAVY, heavy), (LIGHT, light)):
        add_facet(db, kind="session", session_id=session, source="transcript", label=label, body=body)
    review.spool = {"spool_results": 2, "spool_original_chars": 50_000, "spool_reads": 1}
    push_digest(review.client, owner, HEAVY, {**digest_body(), **review.spool})
    now = sql(db, select(func.now()))[0][0]
    plan = fleet_body(SHIPPED)
    plan["repos"][0] = {**plan["repos"][0], "status": "merged", "merged_at": (now - timedelta(days=1)).isoformat()}
    plan["repos"][0]["pr"] = 41
    plan["repos"][1] = {**plan["repos"][1], "status": "merged", "merged_at": (now - timedelta(days=30)).isoformat()}
    push(review.client, owner, plan)
    usage = {
        "total_cost_usd": 0.6,
        "input_tokens": 10,
        "output_tokens": 20,
        "cache_read_input_tokens": 300,
        "cache_creation_input_tokens": 50,
        "peak_context_tokens": 40_000,
        "first_request_cache_read_input_tokens": 0,
        "first_request_cache_creation_input_tokens": 9000,
    }
    tools = [{"gen_ai.tool.name": "Bash", "calls": 1, "timed": 1, "ms": 40_000, "buckets": buckets((40_000, 1))}]
    review.shipped_run = ended_run(review, SHIPPED, usage, {"tools": tools, "compactions": 2, "hooks": []})
    review.older_run = ended_run(review, SHIPPED, {"total_cost_usd": 0.3, "input_tokens": 5}, hours=24 * 10)
    return review


def test_the_nights_figures_hold_the_runtime_and_the_harness_of_the_sessions_and_runs(busy):
    db = busy.db
    held_review(busy)
    ((figures,),) = sql(db, select(tables.curator_figures.c.figures))
    runtime, harness = figures["runtime"], figures["harness"]

    sessions = runtime["sessions"]
    assert sessions["counted"] == 2, "the digest of review says no tokens: it is not counted as 0"
    assert sessions["tokens"] == {
        "input": 200,
        "output": 800,
        "cache_write": 1500,
        "cache_read": 10_000,
        "total": 12_500,
    }
    assert (sessions["cache_read_share"], sessions["priced"], sessions["cost_per_session"]) == (0.8547, 1, 1.5)
    assert sessions["context"]["peak_max"] == 150_000 and sessions["context"]["peak_p50"] == 60_000
    assert sessions["compactions"]["total"] == 2
    assert [entry["evidence"] for entry in sessions["heaviest"]] == [f"session:{HEAVY}", f"session:{LIGHT}"]

    runs = runtime["runs"]
    assert runs["counted"] == 1 and runs["cost_usd"] == 0.6, "a run that ended before the span is left out"
    assert runs["first_request"] == {
        "runs": 1,
        "cache_read_p50": 0,
        "cache_write_p50": 9000,
        "cache_write_tokens": 9000,
        "cold": 1,
    }
    assert runs["compactions"]["total"] == 2 and runs["heaviest"][0]["evidence"] == f"run:{busy.shipped_run}:1"
    merged = runtime["merged_prs"]
    assert (merged["prs"], merged["runs"], merged["cost_usd"], merged["cost_per_pr"]) == (1, 2, 0.9, 0.9), (
        "a pull request costs every run of its plan"
    )
    assert merged["entries"][0]["plan_id"] == SHIPPED and merged["entries"][0]["prs"][0]["pr"] == 41, (
        "the repo that merged a month ago is out of the span"
    )
    assert runtime["unattributed"] == {"runs": 0, "priced_runs": 0, "cost_usd": 0.0, "share": 0.0}
    assert runtime["hook_ms"] == 3600
    stop = runtime["hooks"][0]
    assert (stop["hook"], stop["command"], stop["timed"], stop["p95_ms"], stop["sessions"]) == (
        "Stop",
        STOP,
        4,
        3000,
        2,
    )
    assert runtime["tools"][0]["tool"] == "Bash" and runtime["tools"][0]["runs"] == 1

    assert harness["sessions"] == 2
    sources = {entry["source"]: entry for entry in harness["sources"]}
    assert sources["always_loaded"]["tokens"] == (4400 + 4800) // 4 and sources["skills"]["tokens"] == 4000
    assert sources["mcp_output"]["chars"] == 4000 and sources["tool_output"]["chars"] == 16_000
    assert sources["skill_bodies"]["tokens"] == 500 and "skills_again" not in sources
    assert harness["skill_list"] == {"tokens": 4000, "again_tokens": 1000, "again_share": 0.25, "sessions_again": 2}
    assert harness["skill_bodies"] == [{"skill": "execute-plan", "chars": 2000, "tokens": 500, "sessions": 2}]
    loaded = harness["always_loaded"]
    assert [(entry["repo"], entry["dir"], entry["chars"]) for entry in loaded["repos"]] == [
        ("evo-agents", None, 4400),
        (None, "~/.claude", 400),
    ], "a directory named for a repo of the project names its repo"
    assert harness["spool"] == {"digests": 1, **busy.spool}, "the digest of review said no spool"

    owner = user_id(db, OWNER)
    until = sql(db, select(func.now()))[0][0]

    async def counted():
        async with busy.client.app.state.engine.connect() as conn:
            access = await owner_access(conn, owner, OWNER, PROJECT)
            return await compute_figures(conn, access, until - timedelta(days=7), until, owner)

    first, second = busy.client.portal.call(counted), busy.client.portal.call(counted)
    assert json.dumps([first["runtime"], first["harness"]], sort_keys=True) == json.dumps(
        [second["runtime"], second["harness"]], sort_keys=True
    ), "the same data, the same figures"
    assert first["runtime"]["sessions"] == runtime["sessions"] and first["harness"] == harness


def ledger_metrics(review, proposal_id: int) -> dict:
    response = review.client.get(
        f"/v1/projects/{PROJECT}/curator/proposals/{proposal_id}/ledger", headers=review.headers["owner"]
    )
    assert response.status_code == 200, response.text
    return {item["key"]: item["value"] for item in response.json()["lines"][0]["figures"]["metrics"]}


def test_a_finding_and_a_proposal_of_the_lenses_runtime_and_harness_carry_their_metrics(busy):
    run_id = held_review(busy)
    client, worker = busy.client, busy.worker
    made = finding(
        client,
        worker,
        run_id,
        lens="runtime",
        title="The Stop hook takes 3 s in heavy sessions",
        evidence=[{"kind": "session", "session_id": HEAVY}, {"kind": "run", "run_id": busy.shipped_run, "seq": 1}],
    )
    assert made.status_code == 201, made.text
    assert [item["resolved"] for item in made.json()["evidence"]] == ["facet", "run_event"]
    slow = proposed(client, worker, run_id, lens="runtime", evidence=[{"kind": "session", "session_id": HEAVY}])
    assert ledger_metrics(busy, slow["id"]) == {
        "session_cost_usd": 1.5,
        "cache_write_tokens": 1550.0,
        "context_peak_p95": 150_000.0,
        "compactions": 4.0,
        "hook_ms": 3600.0,
    }
    fixed = proposed(
        client,
        worker,
        run_id,
        lens="harness",
        title="One skill list a session",
        evidence=[{"kind": "session", "session_id": LIGHT}],
    )
    assert ledger_metrics(busy, fixed["id"]) == {
        "always_loaded_tokens": 1200.0,
        "fixed_context_tokens": 7300.0,
        "tool_output_tokens": 5000.0,
        "all_tool_output_tokens": 5000.0,
        "skill_list_again_tokens": 1000.0,
        "skill_body_tokens": 500.0,
    }


def test_schema_0061_takes_the_two_lenses_and_going_back_deletes_what_they_wrote(busy):
    run_id = held_review(busy)
    client, worker = busy.client, busy.worker
    evidence = [{"kind": "run", "run_id": run_id, "seq": 1}]
    for lens in ("runtime", "harness", "cost"):
        made = finding(client, worker, run_id, lens=lens, title=f"a finding of {lens}", evidence=evidence)
        assert made.status_code == 201, made.text
    proposed(client, worker, run_id, lens="harness", evidence=evidence)

    move_to(busy.db, "0060", down=True)
    assert sql(busy.db, select(tables.findings.c.lens)) == [("cost",)]
    assert sql(busy.db, select(func.count()).select_from(tables.proposals))[0][0] == 0
    f = tables.findings
    copied = select(
        f.c.project_id, f.c.run_id, literal("runtime"), f.c.severity, literal("again"), f.c.evidence, f.c.label
    )
    names = ("project_id", "run_id", "lens", "severity", "title", "evidence", "label")
    with pytest.raises(psycopg.errors.CheckViolation, match="findings_lens_check"):
        sql(busy.db, insert(f).from_select(names, copied.where(f.c.lens == "cost")))
    assert migrate(busy.db.dsn).applied == ALL[ALL.index("0061") :]
    again = finding(client, worker, run_id, lens="runtime", title="again", evidence=evidence)
    assert again.status_code == 201, again.text


def add_spend(db, run_id: int, session: str, usd: float | None, estimated: float | None = None, **tokens) -> None:
    values = {"reported_usd": usd, "estimated_usd": estimated, **tokens}
    sql(
        db,
        insert(tables.run_spend).values(run_id=run_id, session=session, model="opus", reports=1, ends={}, **values),
    )


def test_a_resumed_run_costs_its_own_share_and_a_run_without_ledger_rows_keeps_its_usage(busy):
    db = busy.db
    first = ended_run(busy, SHIPPED, {"total_cost_usd": 1.0, "input_tokens": 1}, hours=2)
    second = ended_run(busy, SHIPPED, {"total_cost_usd": 1.7, "input_tokens": 1}, hours=1)
    add_spend(db, first, "sess-resume", 1.0)
    add_spend(db, second, "sess-resume", None, 0.7)
    held_review(busy)
    ((figures,),) = sql(db, select(tables.curator_figures.c.figures))
    runs = figures["runtime"]["runs"]
    assert runs["cost_usd"] == 2.3, "0.6 of a run without ledger rows, then 1.0 and 0.7, not 1.0 and 1.7"
    assert {entry["run"]: entry["cost_usd"] for entry in runs["heaviest"]} == {
        f"run:{first}": 1.0,
        f"run:{second}": 0.7,
        f"run:{busy.shipped_run}": 0.6,
    }
    assert {entry["kind"]: entry["cost_usd"] for entry in runs["by_kind"]} == {"step": 2.3}


def test_a_parked_run_without_usage_takes_its_tokens_from_run_spend(busy):
    db = busy.db
    parked = ended_run(busy, SHIPPED, null(), hours=2)
    kept = ended_run(busy, SHIPPED, {"input_tokens": 7, "output_tokens": 3}, hours=1)
    add_spend(
        db, parked, "sess-a", 1.5, input_tokens=10, output_tokens=20, cache_read_tokens=300, cache_write_tokens=40
    )
    add_spend(db, parked, "sess-b", 0.5, input_tokens=1, output_tokens=2, cache_read_tokens=30, cache_write_tokens=4)
    add_spend(db, kept, "sess-c", 0.25, input_tokens=1000, output_tokens=1000)
    held_review(busy)
    ((figures,),) = sql(db, select(tables.curator_figures.c.figures))
    runs = figures["runtime"]["runs"]
    heaviest = {entry["run"]: entry for entry in runs["heaviest"]}
    assert heaviest[f"run:{parked}"]["tokens"] == 407
    assert heaviest[f"run:{parked}"]["cost_usd"] == 2.0
    assert heaviest[f"run:{kept}"]["tokens"] == 10
    assert runs["tokens"]["cache_read"] >= 330
    assert runs["counted"] == runs["priced"]


def test_a_run_resumed_in_its_session_counts_only_its_run_spend_in_every_figure(busy):
    db = busy.db
    first = ended_run(busy, SHIPPED, {"total_cost_usd": 189.54, "input_tokens": 1}, hours=2)
    resumed = ended_run(busy, SHIPPED, {"total_cost_usd": 190.34, "input_tokens": 1}, hours=1)
    add_spend(db, first, "sess-19976", 189.54)
    add_spend(db, resumed, "sess-19976", 0.80)
    held_review(busy)
    ((figures,),) = sql(db, select(tables.curator_figures.c.figures))
    runs, merged = figures["runtime"]["runs"], figures["runtime"]["merged_prs"]
    assert runs["cost_usd"] == round(0.6 + 190.34, 4)
    heaviest = {entry["run"]: entry["cost_usd"] for entry in runs["heaviest"]}
    assert heaviest[f"run:{first}"] == 189.54 and heaviest[f"run:{resumed}"] == 0.8
    assert [entry["run"] for entry in runs["heaviest"]] == [f"run:{first}", f"run:{resumed}", f"run:{busy.shipped_run}"]
    assert {entry["kind"]: entry["cost_usd"] for entry in runs["by_kind"]} == {"step": runs["cost_usd"]}
    assert (merged["runs"], merged["cost_usd"], merged["cost_per_pr"]) == (4, 191.24, 191.24)


def test_the_runs_that_led_to_no_merged_pull_request_are_counted_apart_once(busy):
    db, owner = busy.db, busy.headers["owner"]
    push(busy.client, owner, fleet_body("explored"))
    ended_run(busy, "explored", {"total_cost_usd": 0.4, "input_tokens": 1}, hours=2)
    ended_run(busy, "explored", {"total_cost_usd": 5.0, "input_tokens": 1}, hours=24 * 10)
    ended_run(busy, None, {"total_cost_usd": 0.25, "input_tokens": 1}, hours=3, **PLANLESS)
    ended_run(busy, None, {"input_tokens": 1}, hours=3, **PLANLESS)
    ended_run(busy, SHIPPED, {"total_cost_usd": 2.0, "input_tokens": 1}, hours=4, session_id="local-a", **LOCAL)
    ended_run(busy, None, {"total_cost_usd": 3.0, "input_tokens": 1}, hours=4, session_id="local-b", **LOCAL)
    held_review(busy)
    ((figures,),) = sql(db, select(tables.curator_figures.c.figures))
    merged, unattributed = figures["runtime"]["merged_prs"], figures["runtime"]["unattributed"]
    assert (merged["runs"], merged["cost_usd"], merged["cost_per_pr"]) == (2, 0.9, 0.9)
    assert unattributed == {"runs": 3, "priced_runs": 2, "cost_usd": 0.65, "share": round(0.65 / 1.55, 4)}
    assert round(merged["cost_usd"] + unattributed["cost_usd"], 4) == 1.55


def test_the_harness_counts_the_tool_output_of_a_worker_run_a_digest_alone_names(busy):
    tools = [
        {"gen_ai.tool.name": "Bash", "calls": 2, "output_chars": 6000},
        {"gen_ai.tool.name": MCP_TOOL, "calls": 1, "output_chars": 2000},
    ]
    ended_run(busy, SHIPPED, {"total_cost_usd": 0.2}, {"tools": tools, "hooks": []})
    twin = ended_run(busy, SHIPPED, {"total_cost_usd": 0.1}, {"tools": tools, "hooks": []})
    f = tables.session_facets
    sql(busy.db, f.update().where(f.c.kind == "run", f.c.run_id == twin).values(session_id=HEAVY))
    held_review(busy)
    ((figures,),) = sql(busy.db, select(tables.curator_figures.c.figures))
    harness = figures["harness"]
    assert harness["sessions"] == 2
    sources = {entry["source"]: entry for entry in harness["sources"]}
    assert sources["mcp_output"]["chars"] == 4000 and sources["tool_output"]["chars"] == 16_000
    assert harness["output"]["runs"] == 1 and harness["output"]["sessions"] == 2, "the run of a held session is out"
    assert harness["output"]["tool_output"]["chars"] == 22_000 and harness["output"]["mcp_output"]["chars"] == 6000
    bash = next(entry for entry in harness["tool_output"] if entry["tool"] == "Bash")
    assert (bash["chars"], bash["sessions"], bash["runs"]) == (22_000, 2, 1)
