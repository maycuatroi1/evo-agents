"""The shapes of what the hub finds for a credential request (``service.resolver``)."""

from __future__ import annotations

from dataclasses import dataclass, field

K12 = "K12"


@dataclass
class Found:
    env_var: str
    project: str
    leased: list[str] = field(default_factory=list)
    bindable: list[tuple[int, str]] = field(default_factory=list)  # (id, name)
    withheld: list[str] = field(default_factory=list)

    @property
    def any(self) -> bool:
        return bool(self.leased or self.bindable or self.withheld)
