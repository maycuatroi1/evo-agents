from __future__ import annotations

import random

import pytest

pytest.importorskip("evo_kgcore")
pytest.importorskip("numpy")

from evo_agents.kg.buildfile.provenance import RowsProvenance  # noqa: E402
from evo_agents.kg.buildfile.view import BuildFile  # noqa: E402
from evo_agents.kg.buildfile.write import write  # noqa: E402
from evo_agents.kg.graph.scope import GraphScope  # noqa: E402
from evo_agents.kg.serve.search import KgSearch  # noqa: E402
from evo_agents.kg.snapshot.core import StoreRows  # noqa: E402
from evo_agents.kg.visibility import Visibility  # noqa: E402
from tests.kg.test_snapshot_fast import node, text  # noqa: E402

MESSAGES = 900
TEAM, OTHER = '["chat:41"]', '["chat:42"]'


class TripProvenance(RowsProvenance):
    trips = 0

    def of(self, elem_id):
        self.trips += 1
        return super().of(elem_id)

    def of_many(self, elem_ids):
        self.trips += 1
        return {i: RowsProvenance.of(self, i) for i in dict.fromkeys(elem_ids)}


def message_id(m: int) -> str:
    return f"plugin.chats:message:{m:04d}"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    rnd = random.Random(11)
    nodes, keyed, wheres = [], [], []
    for m in range(MESSAGES):
        nid, aud = message_id(m), TEAM if m % 3 else OTHER
        props = {"repo": "lumen-api" if m % 2 == 0 else "lumen-web"}
        if m % 10 == 4:
            props["deprecated"] = {"reason": "moved"}
        nodes.append(node(nid, "ChatMessage", f"msg {m}", props, aud))
        keyed.append((f"{nid}#a", (nid, "ChatMessage", f"msg {m}", "", f"ledger {text(rnd, 20)}", aud)))
        wheres.append((nid, "lumen:unit" if m % 4 == 0 else "northwind:unit", None))
    for f in range(60):
        fid = f"lumen:file:docs/ledger_{f:02d}.md"
        nodes.append(node(fid, "File", f"ledger_{f:02d}.md", {"path": f"docs/ledger_{f:02d}.md"}))
        keyed.append((fid, (fid, "File", f"ledger_{f:02d}.md", f"docs/ledger_{f:02d}.md", f"ledger {text(rnd)}")))
    top = ((1, 0), frozenset({"chat:41", "chat:42"}))
    rows = StoreRows("sha256:chats", tuple(sorted(nodes)), (), tuple(sorted(keyed)), {}, top, wheres=tuple(wheres))
    return write(rows, tmp_path_factory.mktemp("chats")), rows


class Session:
    semantic = False
    rank = None
    plain = False
    plain_files = None

    def lookup(self, store, query):
        return None


def search(built, audience, deprecated, kinds, limit, repo=None, per_node=False):
    path, rows = built
    provenance = TripProvenance.of_rows(rows)
    view = BuildFile.open(path, provenance=provenance).view()
    scope = GraphScope("g", ("lumen",))
    tool = KgSearch.__new__(KgSearch)
    tool.session = Session()
    visibility = Visibility(clearance=(1, 0), audience=audience).asking(deprecated=deprecated, scope=scope)
    tool.session.visibility = visibility.reading(view)
    if per_node:
        seen = tool.session.visibility.seen
        tool._visible = lambda found, ids: [found[i] for i in ids if i in found and seen(found[i])]
    hits = tool._search_hits(view, "ledger", kinds, limit, repo)
    return [n["id"] for n in hits], provenance.trips


def in_scope(nid: str) -> bool:
    return nid.startswith("lumen:") or int(nid.rsplit(":", 1)[1]) % 4 == 0


CASES = [
    pytest.param(frozenset({"chat:41", "chat:42"}), False, ["ChatMessage"], 25, None, id="kinds"),
    pytest.param(frozenset({"chat:41", "chat:42"}), False, ["ChatMessage"], 10, "lumen-api", id="kinds-repo"),
    pytest.param(frozenset({"chat:41"}), False, ["ChatMessage"], 25, None, id="restricted"),
    pytest.param(frozenset({"chat:41", "chat:42"}), True, ["ChatMessage"], 25, None, id="deprecated"),
    pytest.param(frozenset({"chat:41", "chat:42"}), False, None, 10, None, id="no-kinds"),
]


@pytest.mark.parametrize(("audience", "deprecated", "kinds", "limit", "repo"), CASES)
def test_a_scoped_search_finds_the_ids_of_the_per_node_check_in_a_few_provenance_trips(
    built, audience, deprecated, kinds, limit, repo
):
    slow, slow_trips = search(built, audience, deprecated, kinds, limit, repo, per_node=True)
    fast, fast_trips = search(built, audience, deprecated, kinds, limit, repo)
    assert fast == slow
    assert len(fast) >= limit
    assert all(in_scope(i) for i in fast)
    assert fast_trips <= 8 and fast_trips * 10 < slow_trips


def test_a_restricted_scoped_search_hides_other_audiences_and_still_fills_the_limit(built):
    shared, _ = search(built, frozenset({"chat:41", "chat:42"}), False, ["ChatMessage"], 25)
    team, _ = search(built, frozenset({"chat:41"}), False, ["ChatMessage"], 25)
    assert len(team) >= 25
    assert all(int(i.rsplit(":", 1)[1]) % 3 for i in team)
    assert any(int(i.rsplit(":", 1)[1]) % 3 == 0 for i in shared)


def test_a_scoped_search_shows_deprecated_nodes_only_when_asked(built):
    hidden, _ = search(built, frozenset({"chat:41", "chat:42"}), False, ["ChatMessage"], 25)
    shown, _ = search(built, frozenset({"chat:41", "chat:42"}), True, ["ChatMessage"], 25)
    assert not any(int(i.rsplit(":", 1)[1]) % 10 == 4 for i in hidden)
    assert any(int(i.rsplit(":", 1)[1]) % 10 == 4 for i in shown)


def test_a_scoped_kinds_and_repo_search_keeps_the_repo(built):
    ids, _ = search(built, frozenset({"chat:41", "chat:42"}), False, ["ChatMessage"], 10, "lumen-api")
    assert ids and all(int(i.rsplit(":", 1)[1]) % 2 == 0 for i in ids)
