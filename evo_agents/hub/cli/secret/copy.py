"""``evo-agents hub secret copy NAME --to URL [--from URL] [--project P]``: copy one of the owner's secrets to another
hub, the value sealed from hub to hub (``docs/credentials.md``, section "Copy a secret to another hub";
``evo_agents.hub.server.credentials.service.transfers``).

The command signs in to each hub with the login this machine saved for exactly that URL (``credentials_for``), so the
token of one hub never goes to the other. ``--from`` is the hub the command signs in to by default. It reads the
secret's kind on the hub it comes from (GET /v1/secrets, never a value), opens a request on the hub it goes to (POST
/v1/secret-transfers), asks the hub it comes from to seal the value to that request's key, which that hub fetches from
the other hub itself (POST /v1/secrets/{name}/seal), and hands the sealed value to the hub it goes to (POST
/v1/secret-transfers/{token}). What it carries is a token and a sealed value: no answer it gets holds the value, and it
prints none. The secret keeps its kind, target and end; it is bound to ``--project`` on the hub it goes to, on any
worker of the caller, or kept personal without it. Standard library only, like the rest of the client.
"""

from __future__ import annotations

import argparse
from dataclasses import replace

from evo_agents.clikit import Arg, Result, Text, returns_object
from evo_agents.hub.cli.base import HubCommand, HubContext
from evo_agents.hub.cli.secret.bindings import SECRET_KEYS, target_text
from evo_agents.hub.cli.secret.resources import Secrets, SecretTransfers
from evo_agents.hub.cli.secret.values import Refused, check_name
from evo_agents.hub.client import (
    Credentials,
    Hub,
    HubError,
    NotSignedIn,
    check_url,
    credentials_in,
    load_credentials,
    login_dir,
)
from evo_agents.hub.credentials.core import FORGE_KIND


def credentials_for(url: str) -> Credentials:
    """The login this machine saved for exactly the hub at ``url``: the one a command signs in with when it is that
    hub's, else the one of ``login_dir``; NotSignedIn, naming the login command, when there is none."""
    url = check_url(url)
    current = None
    try:
        current = load_credentials()
    except NotSignedIn:
        pass
    if current is not None and check_url(current.url) == url:
        return current
    try:
        found = credentials_in(login_dir(url))
    except NotSignedIn:
        found = None
    if found is None or check_url(found.url) != url:
        raise NotSignedIn(f"this machine has no login for the hub at {url}: run `evo-agents hub login --url {url}`")
    return replace(found, url=url)


def copied_text(written: dict, source: str, target: str) -> str:
    verb = "Copied" if written["created"] else "Copied over"
    where = f"for project {written['projects'][0]}" if written["projects"] else "for you alone, bound to no project"
    return (
        f"{verb} secret {written['name']} ({written['kind']}, {target_text(written)}) from {source} to {target}, "
        f"{where}. The value went sealed from hub to hub: this machine never held it, and neither hub shows it."
    )


class SecretCopy(HubCommand):
    name = "copy"
    help = "copy one of your secrets to another hub, the value sealed from hub to hub and never shown"
    output = returns_object(*SECRET_KEYS, "created", schema="SecretWritten")
    arguments = (
        Arg("name", metavar="NAME", help="the secret, by its name on the hub it comes from; it keeps it"),
        Arg("--to", required=True, metavar="URL", help="the hub it goes to, where this machine has a login"),
        Arg(
            "--from", dest="source", metavar="URL", help="the hub it comes from (default: the hub you are signed in to)"
        ),
        Arg(
            "--project",
            metavar="PROJECT",
            help="the project of the hub it goes to whose runs get it, on which you hold writer (admin for kind "
            "forge); left out, the secret is yours alone there",
        ),
    )

    def check(self, args: argparse.Namespace) -> None:
        check_name(args.name)
        check_url(args.to, "--to")
        if args.source is not None:
            check_url(args.source, "--from")

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        source = credentials_for(args.source) if args.source else load_credentials()
        target = credentials_for(args.to)
        source_url, target_url = check_url(source.url), check_url(target.url)
        if source_url == target_url:
            raise Refused("--from and --to name the same hub: a secret is copied to another one")
        secrets = Secrets(Hub(source_url, source.token))
        found = secrets.find(args.name)
        if found is None:
            raise HubError(f"you have no secret named {args.name} on {source_url}: see `evo-agents hub secret list`")
        if found["kind"] == FORGE_KIND and not args.project:
            raise Refused("a secret of kind forge needs --project on the hub it goes to")
        transfers = SecretTransfers(Hub(target_url, target.token))
        opened = transfers.open(
            {"name": args.name, "source": source_url, **({"project": args.project} if args.project else {})}
        )
        sealed = secrets.seal(args.name, {"to": target_url, "transfer": opened["token"]})
        written = transfers.complete(opened["token"], {"sealed": sealed["sealed"]})
        return Result(written, Text(copied_text(written, source_url, target_url)))


SECRET_COPY = SecretCopy()
