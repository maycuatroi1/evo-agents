"""The nodes of a snapshot view (``evo_agents.kg.snapshot.core.SnapshotView``) with their labels and whether the view's
reader sees them, for a caller that decides with a ceiling of its own what a reader may read (the hub's starter
questions, ``evo_agents.hub.kg.runs.questions``)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from evo_agents.kg.visibility import Visibility


@dataclass(frozen=True)
class Labelled:
    node_id: str
    props: dict  # as the view's reader reads them (``SnapshotView.read``)
    level: int
    location: int
    seen: bool  # whether the view's reader (its audience) sees the node
    policy: tuple = ()  # its label, or the labels of its guards (``Visibility.policy``), one of which a reader must pass
    reader: frozenset[str] = frozenset()  # the view's reader

    def within(self, ceiling: tuple[int, int] | None) -> bool:
        """Whether a reader up to ``ceiling`` (level, location) reads the node (``Visibility.reads``); None reads
        nothing."""
        return Visibility.reads(self.policy, self.reader, ceiling)


def labelled_nodes(view, kinds: Sequence[str] = (), node_id: str | None = None) -> Iterator[Labelled]:
    """The nodes of the one build of ``view`` (a ``SnapshotView``): of ``kinds`` (every kind when empty), or the one
    ``node_id`` names."""
    wanted = set(kinds)
    for n in view.snap.nodes:
        if (n["id"] == node_id) if node_id is not None else (not wanted or n["kind"] in wanted):
            seen = view.sees(n)
            read = view.read(n) if seen else n
            label = read["label"]
            yield Labelled(
                n["id"], read["props"], label[0] or 0, label[1] or 0, seen, Visibility.policy(n), view.reader
            )
