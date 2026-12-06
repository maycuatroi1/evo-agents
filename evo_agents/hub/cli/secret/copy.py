"""``evo-agents hub secret copy``: copy a secret to another hub, its value sealed from hub to hub."""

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
