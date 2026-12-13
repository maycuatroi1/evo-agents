from types import SimpleNamespace

import pytest

from evo_agents.hub.server.runs.service.views import without_foreign_account


def view(kind: str = "local", owner: str = "ann"):
    return SimpleNamespace(kind=kind, dispatched_by=owner, claude_email="ann@example.com")


@pytest.mark.parametrize(
    ("kind", "login", "admin", "shown"),
    [
        ("local", "ann", False, True),
        ("local", "bob", True, True),
        ("local", "bob", False, False),
        ("step", "bob", False, True),
    ],
)
def test_email_of_a_local_run_shows_to_owner_and_hub_admin(kind, login, admin, shown):
    user = SimpleNamespace(login=login, admin=admin)
    found = without_foreign_account(view(kind), user)
    assert (found.claude_email is not None) is shown
