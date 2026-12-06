"""What of another project may enter a run: the label check of every read across projects."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from evo_agents.hub.access import UNTRUSTED, ProjectRules
from evo_agents.schema.policy import TOP_AUDIENCE, Label


def _cleared(source: list[str], target: list[str], cap: int) -> int:
    top = -1
    for name in source:
        if name not in target or target.index(name) > cap:
            break
        top += 1
    return top


@dataclass(frozen=True)
class Gate:
    target: ProjectRules
    source: ProjectRules
    ceiling: Label | None
    closed: str | None = None

    @property
    def sink(self) -> str:
        return self.target.hub_sink.sink if self.target.hub_sink is not None else "-"

    def _cap(self) -> str:
        clearance = self.target.hub_sink
        assert clearance is not None
        level = self.target.levels[clearance.level]
        return f"{level}/{self.target.locations[clearance.location]}"

    def why(self, label) -> str | None:
        if self.ceiling is None:
            return self.closed
        found = self.source.stored(label)
        if found is None:
            return "its label cannot be read"
        outside = sorted(found.projects - {self.source.name})
        if outside:
            return f"it names other projects ({', '.join(outside)})"
        named = label if isinstance(label, Mapping) else {}
        through = f"what hub sink {self.sink!r} of project {self.target.name} clears ({self._cap()})"
        if found.level > self.ceiling.level:
            return f"level {named.get('level')} of project {self.source.name} is above {through}"
        if found.location > self.ceiling.location:
            where = named.get("location") or self.source.locations[0]
            return f"location {where} of project {self.source.name} is outside {through}"
        return None

    def passes(self, label) -> bool:
        return self.why(label) is None


def gate(target: ProjectRules, source: ProjectRules) -> Gate:
    clearance = target.hub_sink
    if clearance is None or target.ceiling(target.levels[-1], clearance.sink) is None:
        why = f"project {target.name} declares no usable hub sink, so nothing of another project may enter its runs"
        return Gate(target, source, None, why)
    level = _cleared(source.levels, target.levels, clearance.level)
    location = _cleared(source.locations, target.locations, clearance.location)
    if level < 0 or location < 0:
        lowest = source.levels[0] if level < 0 else source.locations[0]
        why = (
            f"hub sink {clearance.sink!r} of project {target.name} clears nothing of project {source.name}: its "
            f"lowest {'level' if level < 0 else 'location'} {lowest} is not one {target.name} lets in"
        )
        return Gate(target, source, None, why)
    ceiling = Label(level, location, UNTRUSTED, frozenset({source.name}), TOP_AUDIENCE)
    return Gate(target, source, ceiling)


def withheld(reasons: Iterable[str]) -> str:
    counted = Counter(reasons)
    total = sum(counted.values())
    if not total:
        return ""
    left = "1 item of what you may read was" if total == 1 else f"{total} items of what you may read were"
    why = "; ".join(f"{count}: {reason}" if len(counted) > 1 else reason for reason, count in counted.most_common())
    return f"{left} left out, since {why}."
