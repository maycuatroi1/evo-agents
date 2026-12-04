"""Who owns the use cases of an SRS document: the config ``owners`` of the plugin srs names, for each group of use case
codes (``ORD`` of ``UC ORD-3``), the logins of its owners. The plugin srs reads it for the reviews of a use case, and
the Loop for the decision on a plan that leaves out acceptance criteria (``loop.acceptance_gate``)."""

from __future__ import annotations

import re

_GROUP = re.compile(r"([A-Za-z][A-Za-z0-9_]*)-\d+$")  # the group of a code, before its number: ORD of UC ORD-3


def code_group(code: str | None) -> str | None:
    """The group of a use case's code, upper case: ``ORD`` of ``UC ORD-3``; None for no code or one without a
    number."""
    found = _GROUP.search(code.strip()) if code else None
    return found.group(1).upper() if found else None


def owners_of_config(value) -> dict[str, tuple[str, ...]]:
    """The config's ``owners`` as groups of use case codes, upper case, each to its logins; a group with none is left
    out."""
    if not isinstance(value, dict):
        return {}
    found = {}
    for group, logins in value.items():
        if not isinstance(logins, list | tuple):
            continue
        named = tuple(dict.fromkeys(str(login).strip() for login in logins if str(login).strip()))
        if named:
            found[str(group).strip().upper()] = named
    return found


__all__ = ["code_group", "owners_of_config"]
