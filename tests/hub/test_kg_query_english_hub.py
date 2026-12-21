import json
import logging
import os
import secrets as random

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import select

from evo_agents.hub.tables import core as tables
from evo_agents.kg import strategy
from evo_agents.kg.entities import core as entities
from evo_agents.kg.eval.core import TUNE, split_of
from evo_agents.kg.serve import english
from tests.hub import pg
from tests.hub.live import sql
from tests.hub.test_kg_hub_entities import ENV, KEY, kg_hub_context, put_secret

needs_pg = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)
QUERY = "phà đèn lồng rời bến"
ENGLISH = "lantern ferry leaves the pier"


class Provider:
    def __init__(self):
        self.keys: list[str | None] = []
        self.translated: list[str] = []

    def client(self, config, key=None):
        self.keys.append(key)
        provider = self

        class Completions:
            @staticmethod
            def create(**kwargs):
                text = kwargs["messages"][0]["content"]
                if text == english.PROMPT.format(query=text.rsplit("Query: ", 1)[-1]):
                    provider.translated.append(text.rsplit("Query: ", 1)[1])
                    answer = {"english": ENGLISH}
                else:
                    answer = {"nodes": [{"kind": "Concept", "name": "Ferry"}], "edges": []}
                message = type("M", (), {"content": json.dumps(answer)})
                usage = type("U", (), {"prompt_tokens": 10, "completion_tokens": 5})
                return type("Got", (), {"choices": [type("C", (), {"message": message})], "usage": usage})

        return type("Client", (), {"chat": type("Chat", (), {"completions": Completions})})


def tune_id() -> str:
    return next(f"ferry-{n}" for n in range(100) if split_of(f"ferry-{n}") == TUNE)


@needs_pg
def test_a_hub_search_translates_with_the_bound_model_and_skips_the_call_without_a_binding(
    hub_db, tmp_path, s3, monkeypatch, caplog
):
    from evo_agents.hub.server.credentials.models.sealing import Sealer
    from tests.hub import live, test_kg
    from tests.hub.test_kg_upload_extract import extract, open_hub
    from tests.hub.test_kg_upload_project import NEW, notes, project_row, send

    caplog.set_level(logging.DEBUG)
    monkeypatch.delenv(ENV, raising=False)
    english._cache.clear()
    sealer = Sealer(random.token_bytes(32))
    monkeypatch.setattr(test_kg, "HubContext", lambda *a, **k: kg_hub_context(*a, sealer=sealer, **k))
    provider = Provider()
    monkeypatch.setattr(entities, "CLIENT_FACTORY", provider.client)
    client, hub = open_hub(hub_db, tmp_path, s3)
    hub.app.state.sealer = sealer

    def search(query):
        body = {"arguments": {"query": query}, "sink": "claude-code@anthropic"}
        response = hub.client.post(f"/v1/kg/{NEW}/tools/kg_search", json=body, headers=hub.admin)
        assert response.status_code == 200, response.text
        return [r["id"] for r in response.json()["structuredContent"]["results"]]

    def measure():
        body = {"values": {"query_english": "append"}, "split": "tune"}
        response = hub.client.post(f"/v1/kg/{NEW}/measure", json=body, headers=hub.admin)
        assert response.status_code == 200, response.text
        return response.json()

    try:
        assert send(hub, hub.admin, notes(tmp_path))["state"] == "extracting"
        project = project_row(hub)[0]
        values = {**strategy.builtins()["multi-hop-api"].settings, "strategy": "multi-hop-api"}
        put = hub.client.put(f"/v1/kg/{NEW}/settings", json={"values": values}, headers=hub.admin)
        assert put.status_code == 200, put.text
        assert extract(hub) == {"extracted": 1}
        test_kg.run_jobs(hub.db, hub.s3, hub.worker_dir)
        found = search("lantern ferry")
        assert found, "the graph answers the English query"
        assert found[0] == "upload.ferry-notes:file:notes/ferry.md#ferry"
        question = {"id": tune_id(), "question": QUERY, "type": "where", "files": ["upload.ferry-notes:notes/ferry.md"]}
        put = hub.client.put(f"/v1/kg/{NEW}/eval-set", json={"set": NEW, "questions": [question]}, headers=hub.admin)
        assert put.status_code == 200, put.text
        plain = search(QUERY)
        provider.keys.clear()

        unbound = measure()
        assert unbound["candidate"]["hit@5"] == unbound["current"]["hit@5"] == 0
        assert provider.keys == [] and provider.translated == [], "no binding: the candidate asks no model"
        put = hub.client.put(f"/v1/kg/{NEW}/settings", json={"values": {"query_english": "append"}}, headers=hub.admin)
        assert put.status_code == 200, put.text
        assert search(QUERY) == plain
        assert provider.keys == [] and provider.translated == [], "no binding: no call"

        creator = sql(hub_db, select(tables.users.c.id).where(tables.users.c.login == live.ADMIN))[0][0]
        put_secret(hub_db, sealer, creator, "openrouter", KEY, bind=project)
        translated = search(QUERY)
        assert provider.translated == [QUERY] and provider.keys == [KEY]
        assert translated != plain and found[0] in translated[:5]
        assert search(QUERY) == translated and provider.translated == [QUERY], "a second search reads the cache"

        english._cache.clear()
        put = hub.client.put(f"/v1/kg/{NEW}/settings", json={"values": {"query_english": "off"}}, headers=hub.admin)
        assert put.status_code == 200, put.text
        measured = measure()
        assert provider.translated == [QUERY, QUERY], "the candidate asked the bound model"
        assert measured["candidate"]["hit@5"] > measured["current"]["hit@5"]

        put = hub.client.put(f"/v1/kg/{NEW}/settings", json={"values": {"query_english": "append"}}, headers=hub.admin)
        assert put.status_code == 200, put.text
        assert search(QUERY) == translated and provider.translated == [QUERY, QUERY], "bound: the cache answers"
        gone = hub.client.delete("/v1/secrets/openrouter", headers=hub.admin)
        assert gone.status_code == 204, gone.text
        for cache in ("warm", "cold"):
            if cache == "cold":
                english._cache.clear()
            assert search(QUERY) == plain, f"binding removed, {cache} cache: the original query"
            removed = measure()
            assert removed["candidate"]["hit@5"] == removed["current"]["hit@5"] == 0, cache
            assert provider.translated == [QUERY, QUERY], f"binding removed, {cache} cache: no call"
    finally:
        client.__exit__(None, None, None)
        english._cache.clear()
    assert set(provider.keys) == {KEY}
    assert KEY not in caplog.text and ENV not in os.environ
