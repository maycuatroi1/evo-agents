"""The rule of who reads an element of a graph (``evo_agents.kg.visibility.Visibility``: ``sees``, ``under``, ``pick``,
``reads``), run through every place that decides it over the same cases: the masks of a snapshot, its view, the label a
reader reads a guarded element with, the hub run's reads (``labelled``, ``entity_map_reads``), a branch's operations,
the clusters every reader reads and the check that a reader sees a whole build."""

from __future__ import annotations

import json
from dataclasses import dataclass

import pytest

from evo_agents.kg import branch_ops, clusters
from evo_agents.kg.entities import reads as entity_map_reads
from evo_agents.kg.graph.model import guards_text, read_as
from evo_agents.kg.labelled import labelled_nodes
from evo_agents.kg.snapshot import masks as snapshot_masks
from evo_agents.kg.snapshot.core import Snapshot, StoreRows
from evo_agents.kg.visibility import Visibility
from evo_agents.schema.policy import Label

CHAT = frozenset({"chat:41"})
OTHER = frozenset({"chat:42"})
EVERY = frozenset({"*"})
NOBODY = frozenset()

PUBLIC = (0, 0, "T", NOBODY)
INTERNAL = (1, 0, "T", NOBODY)
ELSEWHERE = (0, 1, "T", NOBODY)  # public level, a location above the lowest
SECRET = (2, 1, "T", NOBODY)
IN_CHAT = (0, 0, "T", CHAT)
IN_OTHER = (0, 0, "T", OTHER)
TOP = (0, 0, "T", EVERY)  # the highest audience: only a reader that is every principal reads it

# each element's policy: one label, or the labels of its guards; a guard's props say which guard it is
POLICIES = {
    "public": PUBLIC,
    "internal": INTERNAL,
    "elsewhere": ELSEWHERE,
    "in-chat": IN_CHAT,
    "top": TOP,
    "chat-or-public": (IN_CHAT, PUBLIC),
    "secret-or-chat": (SECRET, IN_CHAT),
    "chat-or-other": (IN_CHAT, IN_OTHER),
    "internal-chat-or-secret": ((1, 0, "T", CHAT), SECRET),
}


@dataclass(frozen=True)
class Case:
    policy: str
    reader: frozenset[str]
    ceiling: tuple[int, int] | None
    reads: bool  # with ``ceiling`` as the reader's grant; None reads nothing
    picked: int | None = 0  # the guard the reader reads the element with (``pick``); 0 for one label it sees


CASES = [
    Case("public", NOBODY, (0, 0), True),
    Case("public", NOBODY, None, False, 0),  # no grant
    Case("internal", NOBODY, (0, 0), False),
    Case("internal", NOBODY, (1, 0), True),
    Case("elsewhere", NOBODY, (1, 0), False),
    Case("elsewhere", NOBODY, (0, 1), True),
    Case("in-chat", NOBODY, (2, 1), False, None),
    Case("in-chat", OTHER, (2, 1), False, None),
    Case("in-chat", CHAT, (0, 0), True),
    Case("in-chat", CHAT | OTHER, (0, 0), True),
    Case("in-chat", EVERY, (0, 0), True),
    Case("top", CHAT | OTHER, (2, 1), False, None),
    Case("top", EVERY, (0, 0), True),
    # guards: any one lets a reader in, the first it reads within the ceiling is the one it reads
    Case("chat-or-public", NOBODY, (0, 0), True, 1),
    Case("chat-or-public", CHAT, (0, 0), True, 0),
    Case("chat-or-public", NOBODY, None, False, 1),
    Case("secret-or-chat", NOBODY, (0, 0), False, 0),  # it sees the first, which is above the ceiling
    Case("secret-or-chat", NOBODY, (2, 1), True, 0),
    Case("secret-or-chat", CHAT, (0, 0), True, 1),
    Case("secret-or-chat", CHAT, (2, 1), True, 0),
    Case("chat-or-other", NOBODY, (2, 1), False, None),
    Case("chat-or-other", OTHER, (0, 0), True, 1),
    Case("chat-or-other", EVERY, (0, 0), True, 0),
    Case("internal-chat-or-secret", CHAT, (0, 0), False, 0),
    Case("internal-chat-or-secret", CHAT, (1, 0), True, 0),
    Case("internal-chat-or-secret", OTHER, (1, 0), False, 1),
    Case("internal-chat-or-secret", OTHER, (2, 1), True, 1),
]


def _guards(policy: tuple) -> tuple:
    return policy if Visibility.guarded(policy) else ()


def _row(nid: str, policy: tuple) -> tuple:
    """The NODE_COLUMNS row of a node of ``policy``: its label its first guard's, its props that guard's index."""
    guards = _guards(policy)
    lvl, loc, integrity, audience = guards[0] if guards else policy
    aud = json.dumps(sorted(audience)) if audience else None
    held = guards_text([(g, {"guard": i}) for i, g in enumerate(guards)]) if guards else None
    props = json.dumps({"guard": 0})
    return (nid, "Note", nid, props, "parsed", 1.0, lvl, loc, integrity, "[]", aud, held)


@pytest.fixture(scope="module")
def graph() -> tuple[StoreRows, Snapshot]:
    rows = StoreRows("sha256:rule", tuple(_row(name, p) for name, p in POLICIES.items()), (), (), {}, ((2, 1), EVERY))
    return rows, Snapshot.from_stored(rows)


def _id(case: Case) -> str:
    return f"{case.policy}-{'+'.join(sorted(case.reader)) or 'none'}-{case.ceiling}"


@pytest.mark.parametrize("case", CASES, ids=_id)
def test_every_place_that_decides_who_reads_an_element_answers_the_rule(case: Case, graph):
    rows, snap = graph
    policy, reader, ceiling = POLICIES[case.policy], case.reader, case.ceiling
    node = snap.nodes[snap.index[case.policy]]
    sees, under = Visibility.sees(policy, reader), Visibility.under(policy, reader, ceiling)
    guards = _guards(policy)

    # the rule
    assert Visibility.policy(node) == policy
    assert Visibility.reads(policy, reader, ceiling) is case.reads
    assert case.reads == (ceiling is not None and sees and under)
    if guards:
        assert Visibility.pick(guards, reader, ceiling) == case.picked
    assert sees == (case.picked is not None)

    # the masks of a snapshot: a byte per policy, the ceiling of a view (None: any level)
    policies = snapshot_masks.of(snap)
    sight = snapshot_masks.Sight(policies, reader)
    number = policies.node[snap.index[case.policy]]
    assert bool(sight.sees[number]) is sees
    assert bool(sight.within(ceiling)[number]) is (sees and under)
    picked_label = None if case.picked is None else (guards[case.picked] if guards else policy)
    assert snapshot_masks.label_read(policies.keys[number], reader, ceiling) == picked_label

    # a view of it, and the row as the reader reads it
    view = snap.view(reader, ceiling)
    assert view.sees(node) is sees and view.under(node, ceiling) is under
    read = read_as(node, reader, ceiling)
    if guards:
        assert (read is None) is (case.picked is None)
    if sees:
        assert view.read(node)["props"]["guard"] == case.picked
        assert view.read(node)["label"] == picked_label
        assert view.node(case.policy) is not None
    else:
        assert view.node(case.policy) is None

    # a reader of a session or of the hub's web: what the view lets through, then the label it reads
    one = Visibility(clearance=ceiling, audience=reader)
    assert (sees and one.label(view.read(node, ceiling)["label"])) is case.reads

    # the hub run's reads with ``ceiling`` as the grant
    (labelled,) = labelled_nodes(view, node_id=case.policy)
    assert labelled.seen is sees and labelled.within(ceiling) is case.reads
    assert (case.policy in {r[0] for r in entity_map_reads.node_rows(view, ceiling)}) is case.reads

    # a branch reads a row by its own label, its first guard: stricter than the rule for a reader of a later guard
    own = guards[0] if guards else policy
    by_label = Visibility.reads(own, reader, ceiling)
    assert (case.policy in branch_ops.visible(rows, reader, ceiling)) is by_label
    assert by_label <= case.reads

    # the clusters every reader reads: a reader of no audience, by the element's own label
    if reader == NOBODY and ceiling is not None and not guards:
        shared = {"label": Label(policy[0], policy[1], policy[2], frozenset(), policy[3])}
        assert clusters.shared(shared, ceiling) is case.reads


def test_a_label_whose_level_or_location_is_unknown_is_above_every_ceiling():
    """A NULL level or location (the columns are nullable) fails closed, as an unreadable guard does."""
    for label in ((None, 0, "T", NOBODY), (0, None, "T", NOBODY)):
        assert Visibility.sees(label, NOBODY)
        assert not Visibility.under(label, NOBODY, (9, 9)) and Visibility.under(label, NOBODY, None)
        assert not Visibility.reads(label, NOBODY, (9, 9))
        assert not Visibility(clearance=(9, 9)).label(label)
        assert not branch_ops._reads(label, NOBODY, (9, 9))
        assert Visibility.pick((label, PUBLIC), NOBODY, (9, 9)) == 1
        assert not Visibility.reads((label,), NOBODY, (9, 9))


@pytest.mark.parametrize(
    ("top", "audience", "clearance", "reader", "whole"),
    [
        ((0, 0), NOBODY, (0, 0), NOBODY, True),
        ((1, 0), NOBODY, (0, 0), NOBODY, False),
        ((0, 1), NOBODY, (1, 0), NOBODY, False),
        ((1, 1), CHAT, (1, 1), NOBODY, False),
        ((1, 1), CHAT, (1, 1), CHAT, True),
        ((1, 1), EVERY, (2, 2), CHAT | OTHER, False),
        ((1, 1), EVERY, (2, 2), EVERY, True),
        (None, NOBODY, (2, 2), NOBODY, False),
        ((0, 0), NOBODY, None, NOBODY, False),
    ],
)
def test_a_reader_sees_a_whole_build_when_its_top_label_and_audience_are_within(
    top, audience, clearance, reader, whole
):
    """``sees_all``: what ``Visibility.reading`` and ``SnapshotSearch`` say of a build before reading it."""
    assert Visibility(clearance=clearance, audience=reader).holds_all(top, audience) is whole
