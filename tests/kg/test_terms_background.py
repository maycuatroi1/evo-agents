import json

import pytest

from evo_agents.kg import settings as kg_settings
from tests.kg.built import sync_build
from tests.kg.hub_graph import hub_session
from tests.kg.projects import commit, make_project, write

OUTBOX = "app:file:app/outbox.py"
MIGRATION = "app:file:migrations/0007_outbox.py"
TEST = "app:file:tests/test_outbox.py"
SERVER_PY = "app:file:app/server.py"
EXPORT = "harness:file:exports/outbox/queue_events.log"


def outbox_project(tmp_path, home):
    project = make_project(tmp_path, home)
    app = tmp_path / "demo-app"
    doc = '"""The queue of events a worker sends."""\n'
    write(
        app / "app/outbox.py", f"{doc}\n\nclass Outbox:\n    def push(self, event):\n        self.queue.append(event)\n"
    )
    write(app / "migrations/0007_outbox.py", '"""Queue events."""\n')
    write(app / "tests/test_outbox.py", '"""Queue events."""\n')
    commit(app, "outbox")
    sync_build(project)
    return project


def set_background(project, on: bool, key: str = "terms_background"):
    tuning = kg_settings.read(project.root)
    kg_settings.write(project.root, kg_settings.of({key: on}, tuning))


def first_five(project, query: str) -> list[str]:
    found = hub_session(project, "agent").call("kg_search", {"query": query})["structuredContent"]
    assert found["terms"]
    return [r["id"] for r in found["results"]][:5]


@pytest.mark.parametrize("key", ["terms_background", "terms_skip_assets", "chat_dates"])
def test_the_terms_flags_are_query_keys_off_by_default(key):
    assert getattr(kg_settings.DEFAULT, key) is False and key in kg_settings.KEYS
    on = kg_settings.of({key: True})
    assert on.overrides() == {key: True}
    assert kg_settings.rebuild_keys(kg_settings.DEFAULT, on) == []
    assert kg_settings.of(json.loads(json.dumps(on.overrides()))) == on
    assert kg_settings.parse_value(key, "off") is False


def test_terms_background_gives_the_glossary_slots_to_source_over_migrations_and_tests(tmp_path, kg_env):
    project = outbox_project(tmp_path, kg_env)
    assert first_five(project, "hàng đợi sự kiện") == [MIGRATION, TEST]
    set_background(project, True)
    assert first_five(project, "hàng đợi sự kiện") == [OUTBOX, MIGRATION]
    assert TEST in first_five(project, "kiểm thử hàng đợi sự kiện")
    assert SERVER_PY in first_five(project, "máy chủ")


def test_terms_skip_assets_keeps_an_exported_copy_out_of_the_glossary_slots(tmp_path, kg_env):
    project = make_project(tmp_path, kg_env)
    write(project.harness.root / "exports/outbox/queue_events.log", "\x00queue events\n")
    app = tmp_path / "demo-app"
    write(app / "app/outbox.py", '"""The queue of events a worker sends."""\n\n\nclass Outbox:\n    pass\n')
    commit(app, "outbox")
    sync_build(project)
    assert EXPORT in first_five(project, "hàng đợi sự kiện")
    set_background(project, True, "terms_skip_assets")
    found = first_five(project, "hàng đợi sự kiện")
    assert EXPORT not in found and OUTBOX in found
