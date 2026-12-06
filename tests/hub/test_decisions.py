"""Decisions of plan runs on the hub: the agent asking its owner, the owner answering, waiting and parking.

The checks step 4 of the plan-runs-and-decisions plan names: a worker's token cannot answer a decision, another writer
gets 403, a second answer gets 409; the answer goes to the run's inbox and the heartbeat counts it; waiting does not
use up the run's timeout; the reaper parks a run that waited 24 hours and cancels one parked 7 days; answering a parked
run queues a run that resumes it, pinned to the same worker, with its session id."""

import logging
from datetime import timedelta

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from evo_agents.hub.config.core import ConfigError, load_config
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.app import create_app
from evo_agents.hub.tables import core as tables
from tests.hub.fake_github import Account
from tests.hub.live import bearer, sql
from tests.hub.test_agent_pool_placement import join
from tests.hub.test_plan_runs import (
    PLAN,
    REPOS,
    dispatch_steps,
    dispatched_plan,
    fleet_step,
    fleet_worker,
    plan_body,
    push,
    ready,
    reported,
    started,
    with_features,
)
from tests.hub.test_runs import (
    GITHUB_IDS,
    OWNER,
    PROJECT,
    PROTOCOL,
    WEB_ONLY,
    audit_rows,
    beat,
    claim,
    control,
    dispatch_from,
    members,
    moved,
    moves,
    recover,
    report,
    state_of,
)
from tests.hub.test_web_auth import cookie, csrf_for, web_sign_in

SESSION = "0199a3c1-0000-7000-8000-00000000000c"
QUESTION = "Which database should the dashboard read?"
OPTIONS = [
    {"key": "sqlite", "label": "Keep SQLite"},
    {"key": "postgres", "label": "Move to Postgres", "description": "One more service to run."},
]
ANSWER_TEXT = "Postgres, and keep the SQLite file as a backup for a week."
NOTHING_RECOVERED = {"lost": 0, "failed": 0, "cancelled": 0, "parked": 0}


@pytest.fixture
def client(hub_db, tmp_path, github):
    with TestClient(create_app(live.hub_config(hub_db, tmp_path, github)), base_url="https://hub.test") as client:
        yield client


@pytest.fixture
def hub(client, github) -> dict:
    """test_plan_runs' ``hub``: the project, its members, and the plan fleet pushed by owner."""
    headers = members(client, github)
    push(client, headers["owner"], plan_body())
    return headers


def ask(client, worker: dict, run_id: int, **extra):
    body = {
        "category": "architecture",
        "question": QUESTION,
        "context": "## Why\nThe plan leaves it open.",
        "options": OPTIONS,
        "recommended": "postgres",
        "recommended_reason": "The dashboard needs concurrent writers.",
        "reversible": False,
        "owner_only": "product_scope",
        "step_key": "2",
        **extra,
    }
    if body["recommended"] is None and "recommended_reason" not in extra:
        body["recommended_reason"] = None  # no recommendation, no reason for it
    body = {key: value for key, value in body.items() if value is not None}
    return client.post(f"/v1/worker/runs/{run_id}/decisions", json=body, headers=worker["headers"])


def asked(client, worker: dict, run_id: int, **extra) -> dict:
    response = ask(client, worker, run_id, **extra)
    assert response.status_code == 201, response.text
    return response.json()


def answer(client, headers, decision_id: int, **body):
    return client.post(f"/v1/projects/{PROJECT}/decisions/{decision_id}/answer", json=body, headers=headers)


def answered(client, headers, decision_id: int, **body) -> dict:
    response = answer(client, headers, decision_id, **body)
    assert response.status_code == 200, response.text
    return response.json()


def decision(client, headers, decision_id: int) -> dict:
    response = client.get(f"/v1/projects/{PROJECT}/decisions/{decision_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def run_view(client, headers, run_id: int) -> dict:
    response = client.get(f"/v1/projects/{PROJECT}/runs/{run_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def inbox(client, worker: dict, run_id: int, ack: int | None = None) -> list[dict]:
    body = {} if ack is None else {"ack": ack}
    response = client.post(f"/v1/worker/runs/{run_id}/inbox", json=body, headers=worker["headers"])
    assert response.status_code == 200, response.text
    return response.json()["messages"]


def waiting(client, hub) -> tuple[dict, dict, dict]:
    """A plan run of fleet, started with a session, that reported step 2 in progress, asked a decision and waits."""
    worker, run = started(client, hub)
    moved(client, worker, run["id"], "running", session_id=SESSION)  # the same state: only the session id is kept
    reported(client, worker, run["id"], 2, "in_progress")
    asked_decision = asked(client, worker, run["id"])
    assert moved(client, worker, run["id"], "waiting")["state"] == "waiting"
    return worker, run, asked_decision


def set_run(hub_db, run_id: int, **values) -> None:
    r = tables.runs
    sql(hub_db, update(r).values(**values).where(r.c.id == run_id))


def park(hub_db, run_id: int) -> None:
    set_run(hub_db, run_id, waiting_since=func.now() - timedelta(seconds=runs.DECISION_WAIT_SECONDS + 1))


def last_reason(hub_db, run_id: int) -> list[tuple]:
    """The reason of the run's latest move, as its ``state`` event holds it."""
    e = tables.run_events
    query = (
        select(e.c.body["reason"].astext)
        .where(e.c.run_id == run_id, e.c.kind == "state")
        .order_by(e.c.seq.desc())
        .limit(1)
    )
    return sql(hub_db, query)


def event_bodies(hub_db, run_id: int, kind: str) -> list[tuple]:
    e = tables.run_events
    return sql(hub_db, select(e.c.body).where(e.c.run_id == run_id, e.c.kind == kind))


# Asking


def test_the_agent_asks_a_decision_of_its_plan_run_and_the_owner_is_notified(client, hub, hub_db):
    worker, run = started(client, hub)
    run_id = run["id"]
    found = asked(client, worker, run_id)
    assert {key: found[key] for key in ("project", "run_id", "run_state", "plan_id", "step_key", "category")} == {
        "project": PROJECT,
        "run_id": run_id,
        "run_state": "running",
        "plan_id": PLAN,
        "step_key": "2",
        "category": "architecture",
    }
    assert found["options"] == [
        {
            "key": "sqlite",
            "label": "Keep SQLite",
            "description": None,
            "recommended": False,
            "waits": False,
            "ends_run": False,
        },
        {
            "key": "postgres",
            "label": "Move to Postgres",
            "description": "One more service to run.",
            "recommended": True,
            "waits": False,
            "ends_run": False,
        },
    ]
    assert (found["recommended"], found["state"], found["owner"], found["answer_run_id"]) == (
        "postgres",
        "open",
        OWNER,
        None,
    )
    assert found["question"] == QUESTION and found["context"] == "## Why\nThe plan leaves it open."
    # readers of the plan see it; someone without a grant does not
    assert decision(client, hub["reader"], found["id"]) == found
    listed = client.get(f"/v1/projects/{PROJECT}/decisions", params={"state": "open"}, headers=hub["reader"]).json()
    assert ([item["id"] for item in listed["decisions"]], listed["total"]) == ([found["id"]], 1)
    assert client.get(f"/v1/projects/{PROJECT}/decisions/{found['id']}", headers=hub["stranger"]).status_code == 404
    assert client.get(f"/v1/projects/{PROJECT}/decisions/999999", headers=hub["reader"]).status_code == 404
    # the owner gets a notification of it, on the web; no one else does
    mine = client.get("/v1/me/notifications", headers=hub["owner"]).json()["notifications"]
    assert [(item["kind"], item["decision_id"], item["decision_state"], item["link"]) for item in mine] == [
        ("decision", found["id"], "open", f"/inbox?decision={found['id']}")
    ]
    assert mine[0]["title"] == f"Run #{run_id} asks: {QUESTION}"
    assert client.get("/v1/me/notifications", headers=hub["other"]).json()["notifications"] == []
    sent = tables.notification_deliveries
    deliveries = sql(hub_db, select(sent.c.channel_id, sent.c.state))
    assert deliveries == [(None, "pending")]
    events = event_bodies(hub_db, run_id, "system")
    assert events[-1][0]["decision"] == {"id": found["id"], "category": "architecture", "step": "2"}


def test_the_decision_list_is_newest_first_filtered_paged_and_holds_the_plans_the_caller_reads(
    client, hub, hub_db, github
):
    public_reader = bearer(live.sign_in(client, github, "public-reader", 650)["token"])
    grant = {"role": "reader", "max_level": "public"}
    granted = client.put(f"/v1/admin/projects/{PROJECT}/grants/public-reader", json=grant, headers=hub["admin"])
    assert granted.status_code == 200, granted.text
    label = {"level": "public", "location": "any", "integrity": "U"}
    pushed = client.put(
        f"/v1/projects/{PROJECT}/plans/open-plan",
        json={"body": plan_body("open-plan"), "label": label},
        headers=hub["owner"],
    )
    assert pushed.status_code == 200, pushed.text
    worker, run = started(client, hub)
    first = asked(client, worker, run["id"])
    second = asked(client, worker, run["id"], step_key=None)
    elsewhere = fleet_worker(client, hub["owner"], "linux-box")
    open_run = dispatched_plan(client, hub["owner"], "open-plan")
    assert claim(client, elsewhere)["id"] == open_run["id"]
    moved(client, elsewhere, open_run["id"], "running")
    # another question: the same one from another run would be merged into the first and take its answer (a3)
    third = asked(client, elsewhere, open_run["id"], question="Which queue should the open plan's jobs use?")
    answered(client, hub["owner"], first["id"], option="postgres")

    def listed(headers, **params) -> tuple[list[int], int]:
        response = client.get(f"/v1/projects/{PROJECT}/decisions", params=params, headers=headers)
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()["decisions"]], response.json()["total"]

    ids = (third["id"], second["id"], first["id"])
    assert listed(hub["reader"]) == ([*ids], 3)
    assert listed(hub["reader"], state="open") == ([third["id"], second["id"]], 2)
    assert listed(hub["reader"], state=["open", "answered"]) == ([*ids], 3)
    assert listed(hub["reader"], state="expired") == ([], 0)
    assert listed(hub["reader"], run_id=run["id"]) == ([second["id"], first["id"]], 2)
    assert listed(hub["reader"], run_id=run["id"], state="answered") == ([first["id"]], 1)
    assert listed(hub["reader"], plan_id="open-plan") == ([third["id"]], 1)
    assert listed(hub["reader"], limit=2) == ([third["id"], second["id"]], 3)
    assert listed(hub["reader"], limit=2, offset=2) == ([first["id"]], 3)
    # a reader up to public reads the decisions of the public plan alone
    assert listed(public_reader) == ([third["id"]], 1)
    assert listed(public_reader, plan_id=PLAN) == ([], 0)


GROUNDS = {
    "recommended_reason": "Postgres is what the other services read already.",
    "reversible": True,
    "undo": "Point DATABASE_URL back at the SQLite file.",
    "evidence": [
        " run:12 ",
        "run:12:4",
        "output:7",
        "P-3/E-2",
        "https://example.org/notes",
        "code:fleet:./api/db.py:9",
    ],
}


def test_a_decision_keeps_its_recommended_reason_reversible_undo_and_decision_evidence_on_every_view(
    client, hub, hub_db
):
    worker, run = started(client, hub)
    found = asked(client, worker, run["id"], **GROUNDS)
    refs = ["run:12", "run:12:4", "output:7", "P-3/E-2", "https://example.org/notes", "code:fleet:api/db.py:9"]
    shown = {"recommended": "postgres", **GROUNDS, "evidence": refs}
    assert {key: found[key] for key in shown} == shown, "each ref as the command line writes it"
    assert {key: decision(client, hub["reader"], found["id"])[key] for key in shown} == shown
    listed = client.get(f"/v1/projects/{PROJECT}/decisions", headers=hub["reader"]).json()["decisions"]
    assert {key: listed[0][key] for key in shown} == shown
    d = tables.decisions
    stored = select(d.c.recommended_reason, d.c.reversible, d.c.undo, d.c.evidence).where(d.c.id == found["id"])
    assert sql(hub_db, stored) == [(GROUNDS["recommended_reason"], True, GROUNDS["undo"], refs)]
    # a question of a class needs none of them, and shows none
    set_run(hub_db, run["id"], autonomy=None)
    plain = asked(
        client, worker, run["id"], category="spend_money", owner_only="money", recommended=None, reversible=None
    )
    assert (plain["recommended_reason"], plain["reversible"], plain["undo"], plain["evidence"]) == (
        None,
        None,
        None,
        [],
    )
    one_way = asked(client, worker, run["id"], reversible=False)
    assert (one_way["reversible"], one_way["undo"]) == (False, None)
    stored = select(d.c.recommended_reason, d.c.reversible, d.c.undo, d.c.evidence).where(d.c.id == plain["id"])
    assert sql(hub_db, stored) == [(None, None, None, None)]


@pytest.mark.parametrize(
    "extra",
    [
        {"recommended": None, "recommended_reason": "Postgres scales."},  # a reason of no recommended option
        {"recommended_reason": "   "},
        {"recommended_reason": "x" * 501},
        {"undo": "Revert it."},  # how to undo, without saying it can be
        {"reversible": False, "undo": "Revert it."},
        {"reversible": True, "undo": "x" * 501},
        {"evidence": [f"run:{n}" for n in range(1, 22)]},
        {"evidence": ["run:0"]},
        {"evidence": ["P-3"]},
        {"evidence": ["http://example.org"]},
        {"evidence": ["https://"]},
        {"evidence": ["output:seven"]},
        {"evidence": ["code:fleet:../outside.py"]},
        {"evidence": [""]},
        {"evidence": "run:12"},
    ],
)
def test_a_recommended_reason_reversible_undo_or_decision_evidence_the_route_does_not_take_gets_422(
    client, hub, hub_db, extra
):
    worker, run = started(client, hub)
    response = ask(client, worker, run["id"], **extra)
    assert response.status_code == 422, response.text
    assert sql(hub_db, select(func.count()).select_from(tables.decisions)) == [(0,)]


@pytest.mark.parametrize(
    "extra",
    [
        {"category": "refactor"},
        {"options": OPTIONS[:1]},
        {"options": [{"key": f"k{n}", "label": f"Option {n}"} for n in range(7)]},
        {"options": [OPTIONS[0], {**OPTIONS[1], "key": "sqlite"}]},
        {"options": [OPTIONS[0], {**OPTIONS[1], "key": "two words"}]},
        {"options": [OPTIONS[0], {**OPTIONS[1], "label": "two\nlines"}]},
        {"recommended": "mysql"},
        {
            "options": [{"key": f"k{n}", "label": "Option", "description": "€" * 1000} for n in range(6)],
            "recommended": None,
        },
        {"question": "   "},
        {"context": "é" * (8 * 1024 + 1)},
        {"step_key": "99"},
    ],
)
def test_a_decision_the_route_does_not_take_gets_422(client, hub, hub_db, extra):
    worker, run = started(client, hub)
    response = ask(client, worker, run["id"], **extra)
    assert response.status_code == 422, response.text
    assert sql(hub_db, select(func.count()).select_from(tables.decisions)) == [(0,)]


def test_only_the_worker_holding_a_plan_run_asks_and_a_run_keeps_at_most_twenty_open(client, hub, hub_db):
    worker, run = started(client, hub)
    other = fleet_worker(client, hub["owner"], "linux-box")
    assert ask(client, other, run["id"]).status_code == 404
    assert ask(client, worker, 999999).status_code == 404
    as_member = {**hub["owner"], **PROTOCOL}
    assert client.post(f"/v1/worker/runs/{run['id']}/decisions", json={}, headers=as_member).status_code == 403
    (single,) = dispatch_steps(client, hub["owner"], [2], plan_id="rollout").json()
    assert claim(client, other)["id"] == single["id"]
    one_step = ask(client, other, single["id"], step_key=None)
    assert one_step.status_code == 404 and "run of one step" in one_step.json()["message"]
    for _ in range(20):
        asked(client, worker, run["id"], step_key=None)
    refused = ask(client, worker, run["id"])
    assert refused.status_code == 409 and "20 decisions open" in refused.json()["message"]


# A credential asked in words (plan hub-attention-runtime, a1 and a6)

CREDENTIAL_COMMAND = "evo-agents worker ask --category credential --env-var"
PROSE_ASKS = [
    pytest.param({"category": "scope", "question": "Please give me TELEGRAM_BOT_TOKEN so the bot can post."}, id="env"),
    pytest.param(
        {
            "category": "architecture",
            "question": "Which bot posts the release notes?",
            "context": "It reads GITLAB_TOKEN.",
        },
        id="env-in-context",
    ),
    pytest.param({"category": "scope", "question": "Can you provide the OpenAI API key for the evals?"}, id="api-key"),
    pytest.param({"category": "scope", "question": "Paste a GitLab token with api scope, please."}, id="token"),
    pytest.param(
        {"category": "architecture", "question": "Add the deploy ssh key to the box, or give me its value?"}, id="ssh"
    ),
    pytest.param(
        {"category": "scope", "question": "Cần anh đăng nhập và cung cấp mật khẩu cho tài khoản bot."}, id="vi"
    ),
]


@pytest.mark.parametrize("extra", PROSE_ASKS)
def test_prose_credential_a_plan_run_asking_a_credentials_value_in_words_gets_422_naming_the_command(
    client, hub, hub_db, caplog, extra
):
    caplog.set_level(logging.DEBUG)
    worker, run = started(client, hub)
    response = ask(client, worker, run["id"], **{"context": None, **extra})
    assert response.status_code == 422, response.text
    said = response.json()["message"]
    assert CREDENTIAL_COMMAND in said and "evo-agents worker env" in said
    if "TELEGRAM_BOT_TOKEN" in extra["question"]:
        assert f"{CREDENTIAL_COMMAND} TELEGRAM_BOT_TOKEN`" in said
    elif "GITLAB_TOKEN" in (extra.get("context") or ""):
        assert f"{CREDENTIAL_COMMAND} GITLAB_TOKEN`" in said
    else:
        assert f"{CREDENTIAL_COMMAND} NAME`" in said
    # a6: the refused question is kept nowhere, nor sent to anyone
    for table in (tables.decisions, tables.notifications, tables.notification_deliveries):
        assert sql(hub_db, select(func.count()).select_from(table)) == [(0,)]
    kept = [
        str(body)
        for (body,) in sql(hub_db, select(tables.run_events.c.body).where(tables.run_events.c.run_id == run["id"]))
    ]
    kept += [str(row) for row in sql(hub_db, select(tables.audit))]
    question = extra["question"]
    assert not any(question in text for text in kept)
    assert question not in caplog.text and question not in said


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param({}, id="no-credential"),
        pytest.param({"question": "Should session tokens expire after a day or a week?"}, id="design-of-tokens"),
        pytest.param(  # run 1937: tokens counted, and "give" and "value" in the same text
            {
                "question": "Values 2, 3 or 5 give the same result, but tokens per file rise from 515.0 to 515.9. "
                "No value avoids it: keep NAMED_SHARED = 3 or drop it?"
            },
            id="counted-tokens",
        ),
        pytest.param(
            {"question": "Retrieval spends tokens on one-line constants. Which value of NAMED_SHARED should we keep?"},
            id="tokens-and-value-in-two-sentences",
        ),
        pytest.param({"question": "Key the cache on CACHE_KEY or on PRIMARY_KEY?"}, id="keys-of-data"),
        pytest.param(  # run 8919: refused four times for "set" next to "Token strategy" and "PUT" next to "run token"
            {
                "question": "Will you run the 3 commands in the attached file and reply with the two run ids?",
                "context": "A run token (evr_...) never reaches the owner's autonomy (PUT /v1/projects/{p}/policy).\n"
                "1. hub policy set with policy-new.json (turns on the Token strategy)\n"
                "2. set the token ceiling and the weekly token budget",
            },
            id="token-strategy",
        ),
        pytest.param({"category": "deploy", "question": "Deploy with OPENAI_API_KEY set from the vault?"}, id="deploy"),
        pytest.param(
            {
                "category": "credential",
                "question": "The bot needs TELEGRAM_BOT_TOKEN.",
                "options": [],
                "recommended": None,
                "credential_request": {"env_var": "TELEGRAM_BOT_TOKEN"},
            },
            id="credential-request",
        ),
    ],
)
def test_prose_credential_other_questions_of_a_plan_run_are_asked_as_before(client, hub, hub_db, extra):
    worker, run = started(client, hub)
    if extra.get("category") == "deploy":  # K6 auto at A5 refuses a deploy question (autonomy_gate): no snapshot
        set_run(hub_db, run["id"], autonomy=None)
    asked(client, worker, run["id"], **extra)


def test_prose_credential_the_gate_holds_plan_and_author_runs_alone():
    from fastapi import HTTPException

    from evo_agents.hub.server.decisions.models import DecisionAsk
    from evo_agents.hub.server.decisions.service.asks import admit_ask

    body = DecisionAsk(category="scope", question="Please give me TELEGRAM_BOT_TOKEN.", options=OPTIONS)
    for kind in ("plan", "author"):
        with pytest.raises(HTTPException) as refused:
            admit_ask(7, kind, body)
        assert refused.value.status_code == 422 and f"{CREDENTIAL_COMMAND} TELEGRAM_BOT_TOKEN" in refused.value.detail
    chat = DecisionAsk(
        category="triage",
        question="Retry, or give me TELEGRAM_BOT_TOKEN?",
        options=OPTIONS,
        owner_only="product_scope",
        recommended="postgres",
        recommended_reason="It takes concurrent writers.",
        reversible=False,
    )
    admit_ask(7, "chat", chat)  # a chat run asks triage as before


@pytest.mark.parametrize(
    ("question", "refused"),
    [
        ("Please paste the GitLab token here.", True),
        ("Give me 300 tokens of context and the API token, please.", True),  # counted tokens aside, one is asked
        ("Cost per file rose by 0.9 tokens. Give it a week?", False),
        ("The token budget is 3000; give each step the same value?", False),
        ("Which tokens_per_file value should the plan accept?", False),
        # run 8919: tokens a model reads and writes, next to a word of giving, ask for no credential
        ("1. hub policy set with policy-new.json (turns on the Token strategy)", False),
        ("Should I set the token ceiling to 2M per night?", False),
        ("Give each step the same token budget?", False),
        ("Set the plan token-and-quota-economy as done?", False),
        ("Give the hard step more tokens, or set max output tokens to 32k?", False),
        ("Đặt trần token 2 triệu và chiến lược token cho mỗi đêm?", False),
        ("A run token never reaches the policy (PUT /v1/projects/{p}/policy).", False),
        ("Anh đăng nhập hub rồi chạy lệnh giúp em nhé?", False),
        # and a credential asked in words still is refused, beside them or alone
        ("Please paste your token.", True),
        ("Can you set the token for the Z.ai account?", True),
        ("Set the token budget to 3000 and paste the bot token here.", True),
        ("Send me the access token, please.", True),
        ("Enter your hub password to continue?", True),
        ("Cung cấp token GitHub cho run nhé?", True),
        ("Anh đăng nhập rồi nhập mật khẩu của bot vào đây nhé?", True),
    ],
)
def test_prose_credential_reads_a_credential_and_its_giving_in_one_sentence(question, refused):
    from evo_agents.hub.credentials.requests import prose_credential

    assert (prose_credential("scope", question, None) is not None) is refused


def test_prose_credential_names_the_two_words_it_read_and_never_the_rest():
    from evo_agents.hub.credentials.requests import prose_credential

    said = prose_credential("scope", "Can you set the token for the northwind-bot account?", None)
    assert said is not None and '(it read "token" and "set" in one sentence)' in said
    assert "northwind" not in said
    named = prose_credential("scope", "Please give me TELEGRAM_BOT_TOKEN.", None)
    assert named is not None and "it read" not in named and "TELEGRAM_BOT_TOKEN" in named


# a3 of plan hub-attention-runtime: a question the run's autonomy leaves to its agent is refused with the card's rule

TAKEN = "2026-10-28T00:00:00+00:00"
LEAVE_TO_MERGE = "May I merge pull request 12 into main?"
LEAVE_TO_DEPLOY = "Can I deploy the hub to production now?"
LEAVE_TO_RELEASE = "Xin phép phát hành v0.25.0?"


def at_level(level: str | None, **overrides) -> dict:
    from evo_agents.hub.autonomy import levels as autonomy_levels

    source = autonomy_levels.pref_source(OWNER, level, overrides or None)
    return autonomy_levels.snapshot(autonomy_levels.effective([source]), TAKEN)


def nothing_kept(hub_db, run_id: int, question: str, caplog) -> None:
    for table in (tables.decisions, tables.notifications, tables.notification_deliveries):
        assert sql(hub_db, select(func.count()).select_from(table)) == [(0,)]
    kept = [str(body) for (body,) in event_bodies(hub_db, run_id, "system")]
    assert not any(question in text for text in kept) and question not in caplog.text


@pytest.mark.parametrize(
    ("level", "extra", "klass"),
    [
        pytest.param(None, {"category": "merge", "question": "Merge it now?"}, "K5", id="merge-a5"),
        pytest.param(None, {"category": "deploy", "question": "Deploy to staging now?"}, "K6", id="deploy-a5"),
        pytest.param("A4", {"category": "deploy", "question": "Deploy to staging now?"}, "K6", id="deploy-a4"),
        pytest.param("A3", {"category": "merge", "question": "Merge it now?"}, "K5", id="merge-a3"),
        pytest.param("A3", {"category": "scope", "question": LEAVE_TO_MERGE}, "K5", id="scope-merge-a3"),
        pytest.param("A4", {"category": "scope", "question": LEAVE_TO_DEPLOY}, "K6", id="scope-deploy-a4"),
        pytest.param(None, {"category": "scope", "question": LEAVE_TO_RELEASE}, "K6", id="scope-release-a5"),
    ],
)
def test_autonomy_gate_a_question_the_runs_autonomy_leaves_to_its_agent_gets_409_quoting_the_cards_rule(
    client, hub, hub_db, caplog, level, extra, klass
):
    from evo_agents.hub.autonomy import card as autonomy_card
    from evo_agents.hub.autonomy.levels import CLASS_NAMES

    caplog.set_level(logging.DEBUG)
    worker, run = started(client, hub)
    set_run(hub_db, run["id"], autonomy=at_level(level))
    response = ask(client, worker, run["id"], **extra)
    assert response.status_code == 409, response.text
    said = response.json()["message"]
    who = autonomy_card.Who(OWNER, "lead", "unit")
    rule = autonomy_card.rule_line(autonomy_card.card(at_level(level), who), klass)
    assert f"leaves {klass} ({CLASS_NAMES[klass]}) to you" in said and "Decision:" in said
    if level is None:
        assert rule.endswith("Every class of action is yours to do.") and "Every class of action is yours" in said
    else:
        assert rule.startswith("- Yours to do (auto): ") and repr(rule) in said
    nothing_kept(hub_db, run["id"], extra["question"], caplog)


@pytest.mark.parametrize(
    ("level", "extra"),
    [
        pytest.param("A3", {"category": "deploy", "question": "Deploy to staging now?"}, id="deploy-k6-notify"),
        pytest.param("A2", {"category": "deploy", "question": "Deploy to staging now?"}, id="deploy-k6-ask"),
        pytest.param("A2", {"category": "merge", "question": "Merge it now?"}, id="merge-k5-asks-on-risk-paths"),
        pytest.param("A1", {"category": "merge", "question": LEAVE_TO_MERGE}, id="merge-k5-ask"),
        pytest.param("A2", {"category": "scope", "question": LEAVE_TO_DEPLOY}, id="scope-deploy-k6-ask"),
        pytest.param(None, {"category": "scope", "question": "Should the export ship in this release or the next?"}),
        pytest.param(None, {"category": "scope", "question": "Drop criterion a4, since main already does it?"}),
        pytest.param(None, {"category": "architecture", "question": LEAVE_TO_DEPLOY}, id="architecture"),
    ],
)
def test_autonomy_gate_a_question_the_runs_autonomy_keeps_to_ask_is_asked_as_before(client, hub, hub_db, level, extra):
    worker, run = started(client, hub)
    set_run(hub_db, run["id"], autonomy=at_level(level))
    asked(client, worker, run["id"], **extra)


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param({"category": "merge", "question": "Merge it now?"}, id="merge"),
        pytest.param({"category": "deploy", "question": "Deploy to staging now?"}, id="deploy"),
        pytest.param({"category": "scope", "question": LEAVE_TO_MERGE}, id="scope-merge"),
    ],
)
def test_autonomy_gate_a_run_without_a_snapshot_asks_as_before(client, hub, hub_db, extra):
    worker, run = started(client, hub)
    set_run(hub_db, run["id"], autonomy=None)
    asked(client, worker, run["id"], **extra)


def test_autonomy_gate_holds_plan_and_author_runs_alone_and_the_scope_words_ask_leave():
    from fastapi import HTTPException

    from evo_agents.hub.autonomy import card as autonomy_card
    from evo_agents.hub.server.decisions.models import DecisionAsk
    from evo_agents.hub.server.decisions.service.asks import admit_ask

    made = autonomy_card.card(at_level(None), autonomy_card.Who(OWNER, "lead", "unit"))
    body = DecisionAsk(category="merge", question="Merge it now?", options=OPTIONS, owner_only="irreversible")
    for kind in ("plan", "author"):
        with pytest.raises(HTTPException) as refused:
            admit_ask(7, kind, body, made)
        assert refused.value.status_code == 409
    admit_ask(7, "plan", body, None)  # no card: as before
    chat = DecisionAsk(
        category="triage",
        question="May I merge into main?",
        options=OPTIONS,
        owner_only="product_scope",
        recommended="postgres",
        recommended_reason="It takes concurrent writers.",
        reversible=False,
    )
    admit_ask(7, "chat", chat, made)
    for category in ("access", "credential", "spend_money", "external_send", "delete_data"):  # run #1675 asked access
        question = DecisionAsk(category=category, question="Will you merge PR #462 by hand?", options=OPTIONS)
        with pytest.raises(HTTPException) as refused:
            admit_ask(7, "plan", question, made)
        assert refused.value.status_code == 409 and "Every class of action is yours" in refused.value.detail, category
    for category in ("architecture", "scope"):
        question = DecisionAsk(
            category=category,
            question="Keep the v1 route?",
            options=OPTIONS,
            owner_only="product_scope",
            recommended="postgres",
            recommended_reason="It takes concurrent writers.",
            reversible=False,
        )
        admit_ask(7, "plan", question, made)
    asking = autonomy_card.card(at_level("A3"), autonomy_card.Who(OWNER, "lead", "unit"))
    kept = [name for name in asking.categories if name not in autonomy_card.FREE_CATEGORIES]
    assert kept, asking.categories
    for category in kept:  # a class the card leaves to ask is asked as before
        question = DecisionAsk(category=category, question="Go ahead?", options=OPTIONS, owner_only="card")
        admit_ask(7, "plan", question, asking)
    asked_class = autonomy_card.asked_class
    assert asked_class("scope", "Is it okay to merge this into the default branch?") == "K5"
    assert asked_class("scope", "Có được merge vào nhánh mặc định không?") == "K5"
    assert asked_class("scope", "May I publish the package to PyPI?") == "K6"
    assert asked_class("scope", "Merge the two steps into one?") is None
    assert asked_class("scope", "Should we deploy on Fridays at all?") is None
    assert asked_class("architecture", "May I merge into main?") is None


# Answering


def test_only_the_runs_owner_answers_and_a_decision_is_answered_once(client, hub, hub_db):
    worker, run, found = waiting(client, hub)
    decision_id = found["id"]
    # the worker's own token never answers: the agent cannot decide for its owner
    by_worker = answer(client, worker["headers"], decision_id, option="postgres")
    assert by_worker.status_code == 403, by_worker.text
    for who, status in (("other", 403), ("reader", 403), ("admin", 403), ("stranger", 404)):
        assert answer(client, hub[who], decision_id, option="postgres").status_code == status, who
    assert "only owner, who dispatched its run" in answer(client, hub["other"], decision_id, option="sqlite").text
    for body in ({}, {"option": "mysql"}, {"text": "  "}, {"text": "x" * (4 * 1024 + 1)}):
        assert answer(client, hub["owner"], decision_id, **body).status_code == 422, body
    assert decision(client, hub["owner"], decision_id)["state"] == "open"

    done = answered(client, hub["owner"], decision_id, option="postgres", text=ANSWER_TEXT)
    assert {key: done[key] for key in ("state", "answer_option", "answer_text", "answered_by", "answer_run_id")} == {
        "state": "answered",
        "answer_option": "postgres",
        "answer_text": ANSWER_TEXT,
        "answered_by": OWNER,
        "answer_run_id": run["id"],
    }
    assert done["answered_at"] is not None and done["delivered_at"] is None
    assert done["answered_via"] is None  # the web and the CLI are no channel; a core plugin's channel names its kind
    again = answer(client, hub["owner"], decision_id, option="sqlite")
    assert again.status_code == 409 and "answered, not open" in again.json()["message"]
    # the audit row names the decision, its run and the option, never the text
    rows = [row for row in audit_rows(hub_db, "decision")]
    assert rows == [
        (
            "decision.answer",
            f"{PROJECT}/{PLAN}#2 decision:{decision_id} run:{run['id']} option=postgres",
            OWNER,
            PROJECT,
        )
    ]
    targets = sql(hub_db, select(tables.audit.c.target))
    assert not [row for row in targets if "SQLite" in row[0] or "backup" in row[0]]
    # answering reads the decision's notification
    unread = client.get("/v1/me/notifications/count", headers=hub["owner"]).json()
    assert unread == {"unread": 0, "open_decisions": 0, "open_proposals": 0}


def test_the_answer_goes_to_the_inbox_the_heartbeat_counts_it_and_the_run_goes_on(client, hub, hub_db):
    worker, run, found = waiting(client, hub)
    run_id = run["id"]
    held = run_view(client, hub["owner"], run_id)
    assert held["state"] == "waiting" and held["waiting_since"] is not None
    (control_,) = beat(client, worker, runs_held=[run_id])["runs"]
    assert (control_["held"], control_["state"], control_["inbox"], control_["decisions"], control_["park"]) == (
        True,
        "waiting",
        0,
        1,
        False,
    )
    answered(client, hub["owner"], found["id"], text=ANSWER_TEXT)
    (control_,) = beat(client, worker, runs_held=[run_id])["runs"]
    assert (control_["inbox"], control_["decisions"]) == (1, 0)
    (message,) = inbox(client, worker, run_id)
    assert message["decision_id"] == found["id"] and message["sent_by"] == OWNER
    assert message["text"] == (
        f"Answer to decision #{found['id']} (architecture): {QUESTION}\nThe owner's answer:\n{ANSWER_TEXT}"
    )
    events = event_bodies(hub_db, run_id, "user_message")
    assert events == [
        ({"text": message["text"], "from": OWNER, "message_id": message["id"], "decision_id": found["id"]},)
    ]
    # the worker hands it to the agent, acknowledges it, and the run goes on
    assert inbox(client, worker, run_id, ack=message["id"]) == []
    assert decision(client, hub["owner"], found["id"])["delivered_at"] is not None
    going = moved(client, worker, run_id, "running")
    assert going["state"] == "running" and going["waiting_since"] is None
    assert [move[1:] for move in moves(hub_db, run_id)[-2:]] == [
        ("running", "waiting", "worker"),
        ("waiting", "running", "worker"),
    ]


def test_a_run_waits_only_for_an_answer_to_a_decision_of_its_own(client, hub, hub_db):
    worker, run = started(client, hub)
    refused = report(client, worker, run["id"], "waiting")
    assert refused.status_code == 409 and "no open decision" in refused.json()["message"]
    found = asked(client, worker, run["id"])
    answered(client, hub["owner"], found["id"], option="sqlite")
    # answered before the turn ended: the answer still waits for the agent, so the run may wait for it
    assert moved(client, worker, run["id"], "waiting")["state"] == "waiting"
    (message,) = inbox(client, worker, run["id"])
    assert message["text"].endswith("Chosen option: sqlite, Keep SQLite.")
    inbox(client, worker, run["id"], ack=message["id"])
    moved(client, worker, run["id"], "running")
    assert report(client, worker, run["id"], "waiting").status_code == 409


def test_waiting_does_not_count_toward_the_timeout(client, hub, hub_db):
    worker = fleet_worker(client, hub["owner"], "mac-mini")
    run = dispatched_plan(client, hub["owner"], timeout_h=2)
    run_id = run["id"]
    claim(client, worker)
    moved(client, worker, run_id, "running")
    # the agent ran an hour, then asked and ended its turn
    set_run(hub_db, run_id, counted_at=func.now() - timedelta(seconds=3600))
    found = asked(client, worker, run_id)
    moved(client, worker, run_id, "waiting")
    spent = run_view(client, hub["owner"], run_id)["run_seconds"]
    assert 3600 <= spent <= 3660
    # nearly all the minutes a run waits before it parks, with heartbeats, use none of the two hours
    set_run(hub_db, run_id, waiting_since=func.now() - timedelta(seconds=runs.DECISION_WAIT_SECONDS - 60))
    beat(client, worker, runs_held=[run_id])
    assert recover(client) == NOTHING_RECOVERED
    assert run_view(client, hub["owner"], run_id)["run_seconds"] == spent
    assert state_of(hub_db, run_id) == "waiting"
    answered(client, hub["owner"], found["id"], option="postgres")
    moved(client, worker, run_id, "running")
    assert recover(client) == NOTHING_RECOVERED
    # the second hour of running time uses up the rest
    set_run(hub_db, run_id, counted_at=func.now() - timedelta(seconds=7201 - spent))
    assert recover(client) == {**NOTHING_RECOVERED, "failed": 1}
    r = tables.runs
    assert sql(hub_db, select(r.c.state, r.c.error).where(r.c.id == run_id)) == [
        ("failed", "it ran past its timeout of 120 minutes")
    ]


# Parking


def test_the_reaper_parks_a_run_waiting_ten_minutes_and_cancels_one_parked_a_week(client, hub, hub_db):
    worker, run, found = waiting(client, hub)
    run_id = run["id"]
    assert recover(client) == NOTHING_RECOVERED
    park(hub_db, run_id)
    assert recover(client) == {**NOTHING_RECOVERED, "parked": 1}
    parked = run_view(client, hub["owner"], run_id)
    assert (parked["state"], parked["lease_expires_at"], parked["waiting_since"]) == ("parked", None, None)
    assert parked["parked_at"] is not None and parked["session_id"] == SESSION
    assert moves(hub_db, run_id)[-1][1:] == ("waiting", "parked", "reaper")
    assert last_reason(hub_db, run_id) == [("nobody answered its decision within 10 minutes",)]
    # the heartbeat lets the worker go of it without cancelling, and its slot is free for another run
    (control_,) = beat(client, worker, runs_held=[run_id])["runs"]
    assert {key: control_[key] for key in ("held", "state", "cancel", "park", "decisions")} == {
        "held": False,
        "state": "parked",
        "cancel": False,
        "park": True,
        "decisions": 1,
    }
    (single,) = dispatch_steps(client, hub["owner"], [2], plan_id="rollout").json()
    assert claim(client, worker)["id"] == single["id"]
    assert decision(client, hub["owner"], found["id"])["run_state"] == "parked"
    assert ready(client, hub["reader"])["plan_run"]["state"] == "parked"  # still the plan's active run
    assert fleet_step(client, hub["owner"], 2)["status"] == "in_progress"

    set_run(hub_db, run_id, parked_at=func.now() - timedelta(days=6, hours=23))
    assert recover(client) == NOTHING_RECOVERED
    set_run(hub_db, run_id, parked_at=func.now() - timedelta(days=7, seconds=1))
    assert recover(client) == {**NOTHING_RECOVERED, "cancelled": 1}
    assert state_of(hub_db, run_id) == "cancelled"
    assert moves(hub_db, run_id)[-1][1:] == ("parked", "cancelled", "reaper")
    assert decision(client, hub["owner"], found["id"])["state"] == "expired"
    back = fleet_step(client, hub["owner"], 2)
    assert (back["status"], back["note"]) == (
        "pending",
        f"run #{run_id} was cancelled: it stayed parked for 7 days without an answer",
    )
    late = answer(client, hub["owner"], found["id"], option="postgres")
    assert late.status_code == 409 and "expired" in late.json()["message"]
    assert ready(client, hub["reader"])["plan_run"] is None


def test_a_waiting_run_whose_cancel_was_asked_is_cancelled_instead_of_parked(client, hub, hub_db):
    worker, run, found = waiting(client, hub)
    assert control(client, hub["owner"], run["id"], "cancel").json()["state"] == "waiting"
    park(hub_db, run["id"])
    assert recover(client) == {**NOTHING_RECOVERED, "cancelled": 1}
    assert state_of(hub_db, run["id"]) == "cancelled"
    assert decision(client, hub["owner"], found["id"])["state"] == "cancelled"


def test_answering_a_parked_run_queues_a_run_that_resumes_it_on_the_same_worker(client, hub, hub_db):
    worker, run, found = waiting(client, hub)
    parked_id = run["id"]
    later = asked(
        client,
        worker,
        parked_id,
        category="architecture",
        question="Keep the run cache in SQLite?",
        step_key=None,
    )
    park(hub_db, parked_id)
    recover(client)
    spent = run_view(client, hub["owner"], parked_id)["run_seconds"]

    done = answered(client, hub["owner"], found["id"], option="postgres")
    new_id = done["answer_run_id"]
    assert new_id is not None and new_id > parked_id
    assert (done["state"], done["run_id"]) == ("answered", parked_id)
    # the parked run is done, resumed by the new one
    old = run_view(client, hub["owner"], parked_id)
    assert old["state"] == "done" and old["finished_at"] is not None
    assert moves(hub_db, parked_id)[-1][1:] == ("parked", "done", "owner")
    assert last_reason(hub_db, parked_id) == [(f"resumed as #{new_id}",)]
    new = run_view(client, hub["owner"], new_id)
    assert {
        key: new[key]
        for key in (
            "kind",
            "state",
            "pinned_worker_id",
            "resume_of_run_id",
            "session_id",
            "repos",
            "run_seconds",
            "runtime",
            "requested_runtime",
            "attempt",
            "timeout_min",
            "dispatched_by",
            "dispatched_via",
        )
    } == {
        "kind": "plan",
        "state": "queued",
        "pinned_worker_id": worker["id"],
        "resume_of_run_id": parked_id,
        "session_id": SESSION,
        "repos": REPOS,
        "run_seconds": spent,
        "runtime": "claude-code",
        "requested_runtime": "claude-code",
        "attempt": 1,
        "timeout_min": 4 * 60,
        "dispatched_by": OWNER,
        "dispatched_via": "machine",  # the parked run's, which its owner dispatched with a token
    }
    assert ready(client, hub["reader"])["plan_run"]["id"] == new_id
    # the decision still open goes with the run that resumes, and may be answered there
    assert decision(client, hub["owner"], later["id"])["run_id"] == new_id
    assert fleet_step(client, hub["owner"], 2)["status"] == "in_progress"  # the work goes on where it was
    assert audit_rows(hub_db, "decision")[-1][1] == (
        f"{PROJECT}/{PLAN}#2 decision:{found['id']} run:{parked_id} option=postgres resumed as run:{new_id}"
    )
    # the heartbeat lets go of the old run without cancelling it, since the new one needs its worktrees
    (control_,) = beat(client, worker, runs_held=[parked_id])["runs"]
    assert (control_["held"], control_["state"], control_["cancel"], control_["park"]) == (False, "done", False, True)

    # only the worker the parked run was on claims it, with the session to resume
    elsewhere = fleet_worker(client, hub["owner"], "linux-box")
    assert claim(client, elsewhere) is None
    spec = claim(client, worker)
    assert (spec["id"], spec["kind"], spec["resume_of_run_id"], spec["session_id"]) == (
        new_id,
        "plan",
        parked_id,
        SESSION,
    )
    moved(client, worker, new_id, "running")
    (message,) = inbox(client, worker, new_id)
    assert message["decision_id"] == found["id"]
    assert message["text"].endswith("Chosen option: postgres, Move to Postgres.")
    assert decision(client, hub["owner"], later["id"])["state"] == "open"
    answered(client, hub["owner"], later["id"], option="sqlite")
    assert [item["decision_id"] for item in inbox(client, worker, new_id)] == [found["id"], later["id"]]


def parked_on_a_node(client, hub, hub_db) -> tuple[dict, dict, dict]:
    """``waiting``, on a ready node of the pool of the project's default agent, which has the account pool
    ``test_runs.members`` gave it (since agent-dedicated-pools only such a node claims the runs of the agent), and the
    run parked."""
    worker = join(client, hub_db, fleet_worker(client, hub["owner"], "mac-mini"), PROJECT)
    run = dispatched_plan(client, hub["owner"])
    assert claim(client, worker)["id"] == run["id"]
    moved(client, worker, run["id"], "running", session_id=SESSION)
    reported(client, worker, run["id"], 2, "in_progress")
    found = asked(client, worker, run["id"])
    moved(client, worker, run["id"], "waiting")
    park(hub_db, run["id"])
    assert recover(client) == {**NOTHING_RECOVERED, "parked": 1}
    return worker, run, found


def fit_of(client, hub, run_id: int, name: str) -> tuple:
    """(diagnosis, fit, reasons) of worker ``name`` for the queued run ``run_id``, as ``queue_fit`` says them."""
    answer = client.get(f"/v1/projects/{PROJECT}/runs/{run_id}/rerun-candidates", headers=hub["owner"])
    assert answer.status_code == 200, answer.text
    (found,) = [item for item in answer.json()["workers"] if item["worker"] == name]
    return answer.json()["diagnosis"], found["fit"], found["reasons"]


def test_a_drained_worker_claims_the_run_that_resumes_one_it_parked_and_nothing_else(client, hub, hub_db):
    worker, run, found = parked_on_a_node(client, hub, hub_db)
    assert client.post(f"/v1/workers/{worker['id']}/drain", headers=hub["owner"]).status_code == 200
    (other,) = dispatch_steps(client, hub["owner"], [2], plan_id="rollout").json()  # older than the resume
    assert beat(client, worker)["drain"] is True and claim(client, worker) is None
    draining = (
        "is draining, and takes only the runs that resume one it parked: on its machine, "
        "`evo-agents worker drain --resume`"
    )
    assert fit_of(client, hub, other["id"], "mac-mini")[1:] == (False, [draining])

    new_id = answered(client, hub["owner"], found["id"], option="postgres")["answer_run_id"]
    assert fit_of(client, hub, new_id, "mac-mini") == (None, True, ["can take it now"])
    # the heartbeat lets its daemon claim, and the claim hands it the resume, never the older run
    assert beat(client, worker)["drain"] is False
    spec = claim(client, worker)
    assert (spec["id"], spec["resume_of_run_id"], spec["session_id"]) == (new_id, run["id"], SESSION)
    assert beat(client, worker, runs_held=[new_id])["drain"] is True
    moved(client, worker, new_id, "running", "failed", error="the agent stopped")
    assert claim(client, worker) is None and state_of(hub_db, other["id"]) == "queued"
    assert fit_of(client, hub, other["id"], "mac-mini")[1:] == (False, [draining])


def test_a_revoked_worker_claims_nothing_even_a_resume_pinned_to_it(client, hub, hub_db):
    worker, _, found = parked_on_a_node(client, hub, hub_db)
    new_id = answered(client, hub["owner"], found["id"], option="postgres")["answer_run_id"]
    w = tables.workers
    sql(hub_db, update(w).values(revoked_at=func.now(), drained_at=func.now()).where(w.c.id == worker["id"]))
    refused = client.post("/v1/worker/claim", json={"wait_s": 0}, headers=worker["headers"])
    assert refused.status_code == 403 and state_of(hub_db, new_id) == "queued"


def test_answering_a_parked_plan_run_with_a_session_per_step_resumes_it_with_one(client, hub, hub_db):
    worker = with_features(client, fleet_worker(client, hub["owner"], "mac-mini"), ["session_per_step"])
    run = dispatched_plan(client, hub["owner"], session_per_step=True)
    assert claim(client, worker)["id"] == run["id"]
    moved(client, worker, run["id"], "running", session_id=SESSION)  # the session of step 2
    reported(client, worker, run["id"], 2, "in_progress")
    found = asked(client, worker, run["id"])
    moved(client, worker, run["id"], "waiting")
    park(hub_db, run["id"])
    recover(client)
    new_id = answered(client, hub["owner"], found["id"], option="postgres")["answer_run_id"]
    new = run_view(client, hub["owner"], new_id)
    assert (new["session_per_step"], new["session_id"], new["resume_of_run_id"]) == (True, SESSION, run["id"])
    spec = claim(client, worker)
    assert (spec["id"], spec["session_per_step"], spec["session_id"]) == (new_id, True, SESSION)


ENDING = {"key": "end", "label": "End the run", "description": "Leave the steps for later.", "ends_run": True}
OWNER_ENDED = "ended: its owner chose an option of a decision that ends it"


def test_answering_a_parked_run_with_an_option_that_ends_it_ends_it_done_and_resumes_nothing(client, hub, hub_db):
    """Hub run #17554: answering a parked run's "end the run" queued a resume, which its owner then had to
    cancel. Now an option that ends the run (``ends_run``) ends the parked run done at once, cancels its other open
    decisions, sets back the step it left in progress, and queues nothing."""
    worker, run = started(client, hub)
    run_id = run["id"]
    moved(client, worker, run_id, "running", session_id=SESSION)
    reported(client, worker, run_id, 2, "in_progress")
    found = asked(client, worker, run_id, options=[*OPTIONS, ENDING])
    later = asked(client, worker, run_id, question="Keep the run cache in SQLite?", step_key=None)
    assert [option["ends_run"] for option in found["options"]] == [False, False, True]
    moved(client, worker, run_id, "waiting")
    park(hub_db, run_id)
    recover(client)

    done = answered(client, hub["owner"], found["id"], option="end")
    assert (done["state"], done["run_id"], done["answer_run_id"]) == ("answered", run_id, run_id)
    assert state_of(hub_db, run_id) == "done"
    assert moves(hub_db, run_id)[-1][1:] == ("parked", "done", "owner")
    why = (
        f"{OWNER} chose 'End the run' on decision #{found['id']}, which ends the run; its plan's steps stay as they are"
    )
    assert last_reason(hub_db, run_id) == [(why,)]
    r = tables.runs
    assert sql(hub_db, select(r.c.id).where(r.c.resume_of_run_id == run_id)) == []
    assert ready(client, hub["reader"])["plan_run"] is None
    assert decision(client, hub["owner"], later["id"])["state"] == "cancelled"
    step = fleet_step(client, hub["owner"], 2)
    assert (step["status"], step["note"]) == ("pending", f"run #{run_id} {OWNER_ENDED}")
    assert audit_rows(hub_db, "decision")[-1][1] == (
        f"{PROJECT}/{PLAN}#2 decision:{found['id']} run:{run_id} option=end ends_run=ended"
    )
    (control_,) = beat(client, worker, runs_held=[run_id])["runs"]  # no run goes on in its session: let it go
    assert (control_["held"], control_["park"]) == (False, False)


def test_answering_a_held_run_with_an_option_that_ends_it_asks_its_worker_to_finish(client, hub, hub_db):
    """Hub runs #17514 and #17527: the owner chose "end the run" and the worker sent the agent back to the
    pending steps. Now the heartbeat says finish, the answer's message says the run ends (``ends_run``), the run may not
    wait again, and its end done sets back the step it left in progress."""
    worker, run = started(client, hub)
    run_id = run["id"]
    moved(client, worker, run_id, "running", session_id=SESSION)
    reported(client, worker, run_id, 2, "in_progress")
    both = ask(client, worker, run_id, options=[*OPTIONS, {**ENDING, "waits": True}])
    assert both.status_code == 422 and "cannot both wait" in both.text
    found = asked(client, worker, run_id, options=[*OPTIONS, ENDING])
    moved(client, worker, run_id, "waiting")
    (control_,) = beat(client, worker, runs_held=[run_id])["runs"]
    assert control_["finish"] is False

    done = answered(client, hub["owner"], found["id"], option="end")
    assert done["answer_run_id"] == run_id and state_of(hub_db, run_id) == "waiting"
    (control_,) = beat(client, worker, runs_held=[run_id])["runs"]
    assert (control_["held"], control_["finish"], control_["inbox"]) == (True, True, 1)
    (message,) = inbox(client, worker, run_id)
    assert message["ends_run"] is True and "This option ends the run" in message["text"]
    assert run_view(client, hub["owner"], run_id)["finish_requested_at"] is not None
    told = [body for (body,) in event_bodies(hub_db, run_id, "system") if (body.get("decision") or {}).get("ends_run")]
    assert told and f"chose 'End the run' on decision #{found['id']}" in told[-1]["text"]
    assert audit_rows(hub_db, "decision")[-1][1].endswith("option=end ends_run=finish")

    moved(client, worker, run_id, "running")
    refused = report(client, worker, run_id, "waiting")
    assert refused.status_code == 409 and "chose to end it" in refused.json()["message"]
    moved(client, worker, run_id, "verifying", "done")
    step = fleet_step(client, hub["owner"], 2)
    assert (step["status"], step["note"]) == ("pending", f"run #{run_id} {OWNER_ENDED}")


def test_a_plain_answer_is_no_end_and_neither_the_autopilot_nor_a_rule_chooses_an_option_that_ends_the_run():
    from evo_agents.hub.server.base.errors import Unprocessable
    from evo_agents.hub.server.decisions.service import autopilot, rules

    assert autopilot.recommended([{"key": "go", "label": "Go"}, {**ENDING, "recommended": True}]) is None
    assert autopilot.recommended([{"key": "go", "label": "Go", "recommended": True}, ENDING])["key"] == "go"
    with pytest.raises(Unprocessable, match="ends the run"):
        rules.refusal(1, "architecture", None, "plan", ENDING)


def test_a_run_that_ends_another_way_cancels_its_open_decisions(client, hub, hub_db):
    worker, run = started(client, hub)
    found = asked(client, worker, run["id"])
    moved(client, worker, run["id"], "failed", error="the agent stopped")
    assert decision(client, hub["owner"], found["id"])["state"] == "cancelled"
    refused = answer(client, hub["owner"], found["id"], option="postgres")
    assert refused.status_code == 409 and "cancelled, not open" in refused.json()["message"]

    # the owner cancels a parked run: its decisions are cancelled with it
    second = dispatched_plan(client, hub["owner"])
    assert claim(client, worker)["id"] == second["id"]
    moved(client, worker, second["id"], "running")
    other = asked(client, worker, second["id"])
    moved(client, worker, second["id"], "waiting")
    park(hub_db, second["id"])
    recover(client)
    assert control(client, hub["owner"], second["id"], "cancel").json()["state"] == "cancelled"
    assert decision(client, hub["owner"], other["id"])["state"] == "cancelled"


def test_revoking_a_worker_cancels_the_runs_parked_on_it(client, hub, hub_db):
    worker, run, found = waiting(client, hub)
    park(hub_db, run["id"])
    recover(client)
    assert client.post(f"/v1/workers/{worker['id']}/revoke", headers=hub["owner"]).status_code == 200
    assert state_of(hub_db, run["id"]) == "cancelled"
    assert decision(client, hub["owner"], found["id"])["state"] == "cancelled"
    assert last_reason(hub_db, run["id"]) == [
        ("its worker mac-mini was revoked, and only it has the session of the parked run",)
    ]


# A worker set to take runs dispatched from the web only


@pytest.fixture
def web_client(hub_db, tmp_path, github):
    """``client`` on a hub that also signs in on the web."""
    config = live.hub_config(hub_db, tmp_path, github, **live.web_changes(github))
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        yield client


@pytest.fixture
def web_hub(web_client, github) -> dict:
    """``hub`` on ``web_client``, with ``owner_web``: the owner's web session and its CSRF header."""
    headers = members(web_client, github)
    push(web_client, headers["owner"], plan_body())
    session = web_sign_in(web_client, github, Account(OWNER, GITHUB_IDS[OWNER]))
    return headers | {"owner_web": {**cookie(session), "X-Evo-CSRF": csrf_for(web_client, session)}}


def message(client, headers, run_id: int, text: str = "Use Postgres."):
    return client.post(f"/v1/projects/{PROJECT}/runs/{run_id}/messages", json={"text": text}, headers=headers)


def test_a_token_cannot_steer_a_run_on_a_worker_that_takes_runs_from_the_web_only(web_client, web_hub, hub_db):
    client, hub = web_client, web_hub
    worker, run, found = waiting(client, hub)  # dispatched with a token before the owner set the worker to web
    run_id = run["id"]
    dispatch_from(client, hub, worker, "web")
    held_by = f"run {run_id} is held by worker mac-mini, which {WEB_ONLY}, as its owner set it, so a token cannot"

    # Held there: neither a message nor an answer from a token reaches its agent.
    refused = answer(client, hub["owner"], found["id"], option="postgres")
    assert refused.status_code == 403
    assert refused.json()["message"] == f"{held_by} answer its decisions: answer on the web; nothing was answered"
    refused = message(client, hub["owner"], run_id)
    assert refused.status_code == 403
    assert refused.json()["message"] == f"{held_by} send its agent a message: send it from the web; nothing was sent"
    assert decision(client, hub["owner"], found["id"])["state"] == "open"
    assert inbox(client, worker, run_id) == []
    actions = [row[0] for row in audit_rows(hub_db, "decision") + audit_rows(hub_db, "run")]
    assert "decision.answer" not in actions and "run.message" not in actions

    # Parked there: a token's answer would resume it on that worker, so nothing is answered and nothing queued.
    park(hub_db, run_id)
    recover(client)
    refused = answer(client, hub["owner"], found["id"], option="postgres")
    assert refused.status_code == 403
    assert refused.json()["message"].startswith(f"run {run_id} was parked on worker mac-mini, which {WEB_ONLY}")
    assert state_of(hub_db, run_id) == "parked"
    r = tables.runs
    assert sql(hub_db, select(func.count()).select_from(r).where(r.c.resume_of_run_id == run_id)) == [(0,)]

    # From the web: the answer resumes it, pinned to the worker, where a token's message is refused too.
    done = answered(client, hub["owner_web"], found["id"], option="postgres")
    new_id = done["answer_run_id"]
    refused = message(client, hub["owner"], new_id)
    assert refused.status_code == 403 and refused.json()["message"].startswith(
        f"run {new_id} is pinned to worker mac-mini, which {WEB_ONLY}"
    )
    assert message(client, hub["owner_web"], new_id).status_code == 201

    # Once the owner lets the worker take runs from anywhere again, a token may steer it.
    dispatch_from(client, hub, worker, "any")
    assert message(client, hub["owner"], new_id).status_code == 201


def test_the_decision_limits_are_the_models():
    assert (runs.DECISION_WAIT_SECONDS, runs.PARKED_DAYS, runs.MAX_ANSWER_BYTES) == (10 * 60, 7, 4 * 1024)


def test_evo_hub_decision_wait_seconds_sets_how_long_a_run_waits_before_the_reaper_parks_it():
    env = {"EVO_HUB_DSN": "postgresql://hub@db/hub"}
    assert load_config(env).decision_wait_seconds == runs.DECISION_WAIT_SECONDS
    assert load_config({**env, "EVO_HUB_DECISION_WAIT_SECONDS": "3"}).decision_wait_seconds == 3
    for value in ("0", "604801", "soon"):
        with pytest.raises(ConfigError) as caught:
            load_config({**env, "EVO_HUB_DECISION_WAIT_SECONDS": value})
        assert caught.value.variable == "EVO_HUB_DECISION_WAIT_SECONDS"
