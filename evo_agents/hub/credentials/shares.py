"""Credential shares: the rules both ends of ``hub account share`` and ``hub secret share`` read, and the terms
warning. Standard library only; docs/credentials.md, section Sharing a secret or an account, describes the design.
"""

from __future__ import annotations

from evo_agents.hub.account_providers import provider_of
from evo_agents.hub.credentials.core import PROVIDER_KIND

USER, UNIT, ALL = GRANTEE_KINDS = ("user", "unit", "all")
SUBSCRIPTION, API_KEY, GIT, ENV = CREDENTIAL_CLASSES = ("subscription", "api_key", "git", "env")
API_KEY_PROVIDERS = frozenset({"anthropic", "openai"})
SUBSCRIPTION_PROVIDERS = frozenset({"claude"})
MAX_BUDGET_USD = 1_000_000
MAX_RUNNING = 100
MAX_SHARE_PROJECTS = 100
MAX_SHARES_PER_SECRET = 100

# One text for the 409, the command line, the web and the audit row share.terms_ack: never reword one apart.
TERMS_WARNING = (
    "This is a personal Claude subscription token. Anthropic's Consumer Terms (section 2) do not allow you to let "
    "anyone else use your account. Anthropic may limit, suspend or close the account without notice. Every request "
    "a run makes with this token is made in your name, as the account holder."
)
ACK_HINT = "To share it anyway, acknowledge the warning: terms_ack true in the API, --ack-terms on the command line."


def credential_class(kind: str, env_var: str | None) -> str:
    if kind == "git":
        return GIT
    if kind == PROVIDER_KIND:
        return API_KEY
    provider = provider_of(env_var or "")
    if provider in SUBSCRIPTION_PROVIDERS:
        return SUBSCRIPTION
    if provider in API_KEY_PROVIDERS:
        return API_KEY
    return ENV


def needs_terms_ack(credential: str) -> bool:
    return credential == SUBSCRIPTION


def terms_refusal() -> str:
    return f"{TERMS_WARNING} {ACK_HINT}"
