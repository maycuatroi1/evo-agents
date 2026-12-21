import threading
from dataclasses import replace

import pytest

from evo_agents.kg import settings as kg_settings
from evo_agents.kg.entities import core as entities
from evo_agents.kg.entities.mapping import EntitiesError
from evo_agents.kg.serve import english
from evo_agents.kg.snapshot.search import SnapshotSearch, SnapshotSession
from evo_agents.schema.policy import Clearance, Label, Policy
from tests.kg.hub_graph import hub_session
from tests.kg.test_serve import built

CONFIG = {"model": "m", "url": "https://llm.lumenops.example/v1", "sink": "llm", "key_env": "LUMEN_LLM_KEY"}
CONFIG_B = {**CONFIG, "url": "https://llm-b.lumenops.example/v1", "sink": "llm-b"}
QUERY = "xếp hạng kết quả"
POLICY = Policy(
    "northwind",
    {
        "policy": {
            "levels": ["public", "internal", "customer"],
            "sinks": [
                {"id": "agent", "kind": "agent-session", "clearance": {"level": "internal"}},
                {"id": "llm", "kind": "llm-backend", "clearance": {"level": "internal"}},
                {"id": "llm-b", "kind": "llm-backend", "clearance": {"level": "customer"}},
                {"id": "llm-low", "kind": "llm-backend", "clearance": {"level": "public"}},
            ],
        }
    },
)
GUARD = {"project": "northwind", "policy": POLICY, "clearance": (1, 0)}
KEYS = {"LUMEN_LLM_KEY": "sk-lumen-bound"}


@pytest.fixture(autouse=True)
def clean_cache():
    english._cache.clear()
    yield
    english._cache.clear()


def answer(monkeypatch, english_text="rank the results", calls=None):
    def fake(config, task, asked, keys=None):
        if calls is not None:
            calls.append((config.get("url"), asked))
        if isinstance(english_text, Exception):
            raise english_text
        if isinstance(english_text, dict):
            return english_text
        return {"english": english_text}

    monkeypatch.setattr(entities, "call_task", fake)


def test_the_setting_is_off_by_default_and_checks_its_value():
    assert kg_settings.DEFAULT.query_english == "off"
    assert kg_settings.of({"query_english": "append"}).query_english == "append"
    assert kg_settings.of({"query_english": None}).query_english == "off"
    with pytest.raises(kg_settings.SettingsError, match="query_english"):
        kg_settings.of({"query_english": "replace"})
    assert kg_settings.of({"query_english": "append"}).overrides() == {"query_english": "append"}


def test_a_vietnamese_query_gets_its_english_rendering_appended_once(monkeypatch):
    calls = []
    answer(monkeypatch, calls=calls)
    assert english.appended(CONFIG, QUERY, **GUARD) == f"{QUERY} rank the results"
    assert english.appended(CONFIG, QUERY, **GUARD) == f"{QUERY} rank the results"
    assert len(calls) == 1


def test_two_targets_a_b_a_each_get_their_own_rendering(monkeypatch):
    calls = []

    def fake(config, task, asked, keys=None):
        calls.append(config["url"])
        return {"english": "from b" if config is CONFIG_B else "from a"}

    monkeypatch.setattr(entities, "call_task", fake)
    got = [english.english_of(c, QUERY, **GUARD) for c in (CONFIG, CONFIG_B, CONFIG)]
    assert got == ["from a", "from b", "from a"]
    assert calls == [CONFIG["url"], CONFIG_B["url"]]


def test_the_cache_is_kept_per_project(monkeypatch):
    calls = []
    answer(monkeypatch, calls=calls)
    other = Policy(
        "lumen-docs",
        {
            "policy": {
                "levels": ["public", "internal"],
                "sinks": [dict(id="llm", kind="llm-backend", clearance={"level": "internal"})],
            }
        },
    )
    english.english_of(CONFIG, QUERY, **GUARD)
    english.english_of(CONFIG, QUERY, project="lumen-docs", policy=other, clearance=(1, 0))
    assert len(calls) == 2


def test_the_cache_key_holds_no_url_nor_key(monkeypatch):
    monkeypatch.setenv("LUMEN_LLM_KEY", "sk-lumen-not-a-real-key")
    answer(monkeypatch)
    english.english_of(CONFIG, QUERY, **GUARD)
    dumped = repr(list(english._cache.items()))
    assert "lumenops" not in dumped and "sk-lumen" not in dumped and "LUMEN_LLM_KEY" not in dumped


@pytest.mark.parametrize(
    "config, guard",
    [
        ({k: v for k, v in CONFIG.items() if k != "sink"}, GUARD),
        ({**CONFIG, "sink": "nowhere"}, GUARD),
        ({**CONFIG, "sink": "agent"}, GUARD),
        ({**CONFIG, "sink": "llm-low"}, GUARD),
        (CONFIG, {**GUARD, "clearance": (2, 0)}),
        (CONFIG, {**GUARD, "policy": None}),
        (CONFIG, {**GUARD, "clearance": None}),
    ],
)
def test_a_sink_not_cleared_for_the_session_is_never_asked(monkeypatch, config, guard):
    calls = []
    answer(monkeypatch, calls=calls)
    assert english.appended(config, QUERY, **guard) == QUERY
    assert calls == []


def test_an_english_query_is_never_sent_to_the_model(monkeypatch):
    calls = []
    answer(monkeypatch, calls=calls)
    assert english.appended(CONFIG, "rank the results", **GUARD) == "rank the results"
    assert calls == []


@pytest.mark.parametrize("failure", [EntitiesError("down"), RuntimeError("boom"), {"english": 3}, "  "])
def test_a_failed_translation_leaves_the_query_as_it_is(monkeypatch, failure):
    answer(monkeypatch, failure)
    assert english.appended(CONFIG, QUERY, **GUARD) == QUERY
    assert english._pending._value == english.MAX_PENDING


def test_a_slow_translation_leaves_the_query_as_it_is_and_pending_work_is_bounded(monkeypatch):
    release = threading.Event()
    calls = []

    def slow(config, task, asked, keys=None):
        calls.append(asked)
        release.wait(5)
        return {"english": "late"}

    monkeypatch.setattr(entities, "call_task", slow)
    monkeypatch.setattr(english, "TIMEOUT_SECONDS", 0.05)
    try:
        for n in range(english.MAX_PENDING + 3):
            assert english.appended(CONFIG, f"{QUERY} {n}", **GUARD) == f"{QUERY} {n}"
        assert len(calls) == english.MAX_PENDING
    finally:
        release.set()
    english._pool.submit(lambda: None).result(5)
    for _ in range(english.MAX_PENDING):
        assert english._pending.acquire(timeout=5)
    for _ in range(english.MAX_PENDING):
        english._pending.release()


def test_a_managed_rendering_asks_only_with_the_bound_key_never_the_environment(monkeypatch):
    calls = []
    monkeypatch.setenv("LUMEN_LLM_KEY", "sk-lumen-from-the-environment")
    answer(monkeypatch, calls=calls)
    assert english.renderings(CONFIG, [QUERY], keys={}, **GUARD) == {}
    assert english.renderings({k: v for k, v in CONFIG.items() if k != "key_env"}, [QUERY], keys=KEYS, **GUARD) == {}
    assert english.renderings({**CONFIG, "command": ["x"]}, [QUERY], keys=KEYS, **GUARD) == {}
    assert calls == []
    assert english.renderings(CONFIG, [QUERY, QUERY, "rank"], keys=KEYS, **GUARD) == {QUERY: "rank the results"}
    assert len(calls) == 1


def test_no_model_configured_leaves_the_query_as_it_is(monkeypatch):
    answer(monkeypatch)
    assert english.appended(None, QUERY, **GUARD) == QUERY
    assert english.appended({}, QUERY, **GUARD) == QUERY


def ids_of(session, query):
    return [r["id"] for r in session.call("kg_search", {"query": query})["structuredContent"]["results"]]


def with_setting(session, **kw):
    session.graph_store.tuning = replace(session.graph_store.tuning, **kw)


def rendered(session, *queries):
    guard = {"project": session.project.name, "policy": session.policy, "clearance": session.clearance}
    session.english = english.renderings(CONFIG, queries, keys=KEYS, **guard)


def cleared_session(tmp_path, kg_env, level="internal"):
    session = hub_session(built(tmp_path, kg_env), "agent")
    names = session.policy.levels
    session.policy.sinks["llm"] = Clearance("llm", "llm-backend", names.index(level), len(session.policy.locations) - 1)
    return session


def test_with_the_setting_off_a_search_is_the_same_and_asks_no_model(tmp_path, kg_env, monkeypatch):
    calls = []
    answer(monkeypatch, "server handle", calls)
    session = cleared_session(tmp_path, kg_env)
    before = session.call("kg_search", {"query": "bộ xử lý yêu cầu"})
    with_setting(session, entities=CONFIG, query_english="off")
    assert session.call("kg_search", {"query": "bộ xử lý yêu cầu"}) == before
    assert calls == []


def test_with_append_a_vietnamese_query_ranks_with_its_english_and_an_english_one_is_unchanged(
    tmp_path, kg_env, monkeypatch
):
    calls = []
    answer(monkeypatch, "server handle", calls)
    session = cleared_session(tmp_path, kg_env)
    plain_vi = ids_of(session, "bộ xử lý yêu cầu")
    plain_en = ids_of(session, "server handle")
    with_setting(session, entities=CONFIG, query_english="append")
    assert ids_of(session, "bộ xử lý yêu cầu") == plain_vi
    assert calls == []
    rendered(session, "bộ xử lý yêu cầu", "server handle")
    assert ids_of(session, "bộ xử lý yêu cầu") == plain_en != plain_vi
    assert len(calls) == 1
    assert ids_of(session, "server handle") == plain_en
    assert len(calls) == 1


def test_with_append_a_sink_below_the_session_is_not_asked(tmp_path, kg_env, monkeypatch):
    calls = []
    answer(monkeypatch, "server handle", calls)
    session = cleared_session(tmp_path, kg_env, level="public")
    plain = session.call("kg_search", {"query": "bộ xử lý yêu cầu"})
    with_setting(session, entities=CONFIG, query_english="append")
    rendered(session, "bộ xử lý yêu cầu")
    assert session.call("kg_search", {"query": "bộ xử lý yêu cầu"}) == plain
    assert calls == []


def test_with_append_a_failed_translation_gives_the_plain_results(tmp_path, kg_env, monkeypatch):
    answer(monkeypatch, EntitiesError("down"))
    session = cleared_session(tmp_path, kg_env)
    plain = session.call("kg_search", {"query": "bộ xử lý yêu cầu"})
    with_setting(session, entities=CONFIG, query_english="append")
    rendered(session, "bộ xử lý yêu cầu")
    assert session.call("kg_search", {"query": "bộ xử lý yêu cầu"}) == plain


def test_the_snapshot_search_never_translates(tmp_path, kg_env, monkeypatch):
    calls = []
    answer(monkeypatch, "server handle", calls)
    session = cleared_session(tmp_path, kg_env)
    store = session.store()

    def snapshot(**kw):
        return SnapshotSession(
            SnapshotSearch(store.snap, session.clearance, session.audience, tuning=replace(store.tuning, **kw))
        ).call("kg_search", {"query": "bộ xử lý yêu cầu"})

    assert snapshot(entities=CONFIG, query_english="append") == snapshot(query_english="off")
    assert calls == []


@pytest.mark.parametrize("cold", [False, True])
def test_search_and_measure_use_the_rendering_only_while_the_binding_is_bound(monkeypatch, cold):
    import asyncio

    pytest.importorskip("sqlalchemy", reason="the hub's rendering needs the hub-server extra")
    from evo_agents.hub.server.kg.service import query_english

    calls = []
    answer(monkeypatch, calls=calls)
    binding = {}

    async def model_keys(state, project_id, config):
        return dict(binding)

    monkeypatch.setattr(query_english, "model_keys", model_keys)
    tuning = replace(kg_settings.DEFAULT, query_english="append", entities=CONFIG, strategy="multi-hop-api")
    ceiling = Label(GUARD["clearance"][0], GUARD["clearance"][1], "U", frozenset({GUARD["project"]}))

    def search():
        found = asyncio.run(
            query_english.rendering(None, 1, GUARD["project"], POLICY, ceiling, tuning, "kg_search", {"query": QUERY})
        )
        return QUERY in found

    def measure():
        keys = asyncio.run(query_english.model_keys(None, 1, query_english.model_of(tuning)))
        return QUERY in english.renderings(query_english.model_of(tuning), [QUERY], keys=keys, **GUARD)

    steps = []
    for keys in ({}, KEYS, KEYS, {}):
        binding.clear()
        binding.update(keys)
        if cold and not keys and steps:
            english._cache.clear()
        steps.append((search(), measure()))
    assert steps == [(False, False), (True, True), (True, True), (False, False)]
    assert len(calls) == 1
