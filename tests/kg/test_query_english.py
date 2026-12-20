import pytest

from dataclasses import replace

from evo_agents.kg import settings as kg_settings
from evo_agents.kg.entities import core as entities
from evo_agents.kg.entities.mapping import EntitiesError
from evo_agents.kg.serve import english
from tests.kg.hub_graph import hub_session
from tests.kg.test_serve import built

CONFIG = {"model": "m", "url": "https://llm.lumenops.example/v1"}


@pytest.fixture(autouse=True)
def clean_cache():
    english._cache.clear()
    yield
    english._cache.clear()


def answer(monkeypatch, english_text="rank the results", calls=None):
    def fake(config, task, asked, keys=None):
        if calls is not None:
            calls.append(asked)
        if isinstance(english_text, Exception):
            raise english_text
        return {"english": english_text}

    monkeypatch.setattr(entities, "call_task", fake)


def test_the_setting_is_off_by_default_and_checks_its_value():
    assert kg_settings.DEFAULT.query_english == "off"
    assert kg_settings.of({"query_english": "append"}).query_english == "append"
    assert kg_settings.of({"query_english": None}).query_english == "off"
    with pytest.raises(kg_settings.SettingsError, match="query_english"):
        kg_settings.of({"query_english": "replace"})
    assert kg_settings.of({"query_english": "append"}).overrides() == {"query_english": "append"}


def test_a_vietnamese_query_gets_its_english_rendering_appended(monkeypatch):
    calls = []
    answer(monkeypatch, calls=calls)
    assert english.appended(CONFIG, "xếp hạng kết quả") == "xếp hạng kết quả rank the results"
    assert english.appended(CONFIG, "xếp hạng kết quả") == "xếp hạng kết quả rank the results"
    assert len(calls) == 1


def test_an_english_query_is_never_sent_to_the_model(monkeypatch):
    calls = []
    answer(monkeypatch, calls=calls)
    assert english.appended(CONFIG, "rank the results") == "rank the results"
    assert calls == []


@pytest.mark.parametrize("failure", [EntitiesError("down"), RuntimeError("boom"), {"english": 3}, "  "])
def test_a_failed_translation_leaves_the_query_as_it_is(monkeypatch, failure):
    answer(monkeypatch, failure)
    assert english.appended(CONFIG, "xếp hạng kết quả") == "xếp hạng kết quả"


def test_a_slow_translation_leaves_the_query_as_it_is(monkeypatch):
    import threading

    release = threading.Event()

    def slow(config, task, asked, keys=None):
        release.wait(5)
        return {"english": "late"}

    monkeypatch.setattr(entities, "call_task", slow)
    monkeypatch.setattr(english, "TIMEOUT_SECONDS", 0.05)
    assert english.appended(CONFIG, "xếp hạng kết quả") == "xếp hạng kết quả"
    release.set()


def test_no_model_configured_leaves_the_query_as_it_is(monkeypatch):
    answer(monkeypatch)
    assert english.appended(None, "xếp hạng kết quả") == "xếp hạng kết quả"
    assert english.appended({}, "xếp hạng kết quả") == "xếp hạng kết quả"


def ids_of(session, query):
    return [r["id"] for r in session.call("kg_search", {"query": query})["structuredContent"]["results"]]


def with_setting(session, **kw):
    session.graph_store.tuning = replace(session.graph_store.tuning, **kw)


def test_with_the_setting_off_a_search_is_the_same_and_asks_no_model(tmp_path, kg_env, monkeypatch):
    calls = []
    answer(monkeypatch, "server handle", calls)
    session = hub_session(built(tmp_path, kg_env), "agent")
    before = session.call("kg_search", {"query": "bộ xử lý yêu cầu"})
    with_setting(session, entities=CONFIG, query_english="off")
    assert session.call("kg_search", {"query": "bộ xử lý yêu cầu"}) == before
    assert calls == []


def test_with_append_a_vietnamese_query_ranks_with_its_english_and_an_english_one_is_unchanged(
    tmp_path, kg_env, monkeypatch
):
    calls = []
    answer(monkeypatch, "server handle", calls)
    session = hub_session(built(tmp_path, kg_env), "agent")
    plain_vi = ids_of(session, "bộ xử lý yêu cầu")
    plain_en = ids_of(session, "server handle")
    with_setting(session, entities=CONFIG, query_english="append")
    assert ids_of(session, "bộ xử lý yêu cầu") == plain_en != plain_vi
    assert len(calls) == 1
    assert ids_of(session, "server handle") == plain_en
    assert len(calls) == 1


def test_with_append_a_failed_translation_gives_the_plain_results(tmp_path, kg_env, monkeypatch):
    answer(monkeypatch, EntitiesError("down"))
    session = hub_session(built(tmp_path, kg_env), "agent")
    plain = session.call("kg_search", {"query": "bộ xử lý yêu cầu"})
    with_setting(session, entities=CONFIG, query_english="append")
    assert session.call("kg_search", {"query": "bộ xử lý yêu cầu"}) == plain
