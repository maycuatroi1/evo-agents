"""Login sessions of browser identities: a run of kind browser in which a person logs an identity in. Pure
functions shared by the api and the worker daemon."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

KIND = "browser"
TIMEOUT_MINUTES = 30
MAX_ATTEMPTS = 1
MAX_URL_CHARS = 2000
NEEDS_LOGIN_NOTICE = "browser_needs_login"
SCHEMES = ("https", "http")


CATEGORY = "login"
LOGIN_DONE = "done"
LOGIN_SKIP = "skip"
LOGIN_OPTIONS = (
    (LOGIN_DONE, "Done: I signed in", "The browser holds the session now. The profile is saved to the identity."),
    (LOGIN_SKIP, "Skip", "Do not sign in. The agent goes on without it and nothing is saved."),
)
LOGIN_REASON = (
    "The run asked for this login to go on with its work; once you sign in, the identity keeps the session for its "
    "later runs too."
)
CHOSEN = re.compile(r"Chosen option: ([A-Za-z0-9][A-Za-z0-9_-]{0,31}),")


def chosen_option(message: str) -> str | None:
    lines = message.split("\n", 2)
    found = CHOSEN.match(lines[1]) if len(lines) > 1 else None
    return found.group(1) if found else None


def title_of(identity: str, *, move: bool = False, worker: str | None = None) -> str:
    where = f" on {worker}" if move and worker else ""
    return f"{'Move' if move else 'Log in'} browser identity {identity}{where}"[:200]


def default_url(domains: list[str] | tuple[str, ...]) -> str:
    return f"https://{domains[0]}/" if domains else "about:blank"


def valid_url(url: str) -> bool:
    if not url or len(url) > MAX_URL_CHARS or any(ord(char) < 0x21 or ord(char) == 0x7F for char in url):
        return False
    try:
        parts = urlsplit(url)
        return parts.scheme.lower() in SCHEMES and bool(parts.hostname)
    except ValueError:
        return False


def needs_login_title(identity: str) -> str:
    return f"Browser identity {identity} needs a new login"[:200]


LOGIN_QUESTION = "Sign in to {name} for run #{run}?"
STEP_REFUSAL = (
    "run {run} is a {kind} run and cannot wait for a person: browser identity {name} is set to needs_login and the "
    "run fails. Log the identity in on the Browser page of project {project}, then dispatch the run again."
)


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def holds_host(domains: list[str] | tuple[str, ...], url: str) -> bool:
    host = host_of(url)
    return any(host == domain or host.endswith("." + domain) for domain in domains)


OUTSIDE = (
    " Note: {host} is outside the domains of browser identity {name}, so no earlier sign-in of the identity carries "
    "over to it; saving this login adds {host} to the identity."
)

UNSAVED = (
    "Not saved: no signed-in cookie of {host} is in the browser. Sign in on {host} in this view, then press Save "
    "again; the identity stays at its version and the decision stays open."
)


def domains_line(domains: list[str] | tuple[str, ...], url: str) -> str:
    kept = ", ".join(f"`{domain}`" for domain in domains) or "none"
    if holds_host(domains, url):
        return f"- Domains the identity keeps: {kept}"
    host = urlsplit(url).hostname
    return f"- Domains the identity keeps: {kept}. **`{host}` is not one of them yet**: saving the login adds it."


def login_context(
    name: str, url: str, reason: str, project: str, run_id: int, domains: list[str] | tuple[str, ...] = ()
) -> str:
    return (
        f"The agent of run #{run_id} needs browser identity **{name}** signed in.\n\n"
        f"- Why: {reason.strip()}\n"
        f"- Page: {url}\n"
        f"{domains_line(domains, url)}\n"
        "- Sign in: press **Sign in** on this decision. A login session opens this page on the identity's worker; "
        "its Save keeps the profile and answers Done.\n"
        f"- Run: [run #{run_id}](/p/{project}/runs/{run_id})\n\n"
        "Done saves the signed-in profile to the identity and the agent goes on. Skip saves nothing."
    )
