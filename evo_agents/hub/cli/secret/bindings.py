"""Where a secret or an account is bound (workers, pools or anywhere), and ``hub secret bind``."""

from __future__ import annotations

import argparse

from evo_agents.clikit import Arg, Result, Table, UsageError, returns_object
from evo_agents.hub.cli.base import HubCommand, HubContext, when
from evo_agents.hub.cli.secret.resources import Secrets
from evo_agents.hub.credentials.core import FORGE_KIND, SECRET_NAME

BOTH = "give --worker or --pool, not both: a pool covers each of its nodes already"
SECRET_KEYS = (
    "name",
    "kind",
    "env_var",
    "url_prefix",
    "username",
    "environment",
    "projects",
    "workers",
    "pools",
    "expires_at",
    "created_at",
    "updated_at",
    "shares",
)
SECRET_COLUMNS = ("NAME", "KIND", "TARGET", "PROJECTS", "WORKERS", "EXPIRES (UTC)", "UPDATED (UTC)")


def pool_arg(runs: str = "get") -> Arg:
    return Arg(
        "--pool",
        action="append",
        metavar="NAME",
        help=f"only runs on a node of this worker pool of yours {runs} it, those that join later too; repeat it for "
        "several; not with --worker",
    )


def where_text(item: dict) -> str:
    if item.get("pools"):
        return "on pool " + ", ".join(item["pools"])
    return "on " + (", ".join(item["workers"]) if item["workers"] else "any worker of yours")


def where_cell(item: dict) -> str:
    return ", ".join([*item["workers"], *(f"pool {name}" for name in item.get("pools") or ())]) or "any"


def bound_to(args, existing: dict | None) -> dict:
    if args.worker and args.pool:
        raise ValueError(BOTH)
    if args.worker is not None or args.pool is not None:
        return {"workers": args.worker or [], "pools": args.pool or []}
    if existing is None:
        return {"workers": [], "pools": []}
    return {"workers": existing["workers"], "pools": existing.get("pools") or []}


def target_text(secret: dict) -> str:
    if secret["kind"] == "env":
        labelled = f" ({secret['environment']})" if secret.get("environment") else ""
        return (secret["env_var"] or "-") + labelled
    if secret["kind"] == FORGE_KIND:
        return secret["url_prefix"] or "-"
    return f"{secret['url_prefix']} as {secret['username']}"


def secret_row(secret: dict) -> tuple:
    return (
        secret["name"],
        secret["kind"],
        target_text(secret),
        ", ".join(secret["projects"]) or "-",
        "-" if secret["kind"] == FORGE_KIND or not secret["projects"] else where_cell(secret),
        when(secret["expires_at"]),
        when(secret["updated_at"]),
    )


def rebinding(args) -> dict:
    body = {"projects": args.project} if args.project else {}
    if args.pool:
        return {**body, "pools": args.pool}
    if args.worker or args.anywhere:
        return {**body, "workers": args.worker or []}
    return body


def check_secret_name(name: str) -> None:
    if not SECRET_NAME.fullmatch(name):
        raise UsageError(f"{name!r} is not a secret's name")


WHERE = (
    Arg(
        "--worker",
        action="append",
        metavar="NAME",
        help="only runs on this worker of yours get it; repeat it for several; not with --pool",
    ),
    pool_arg(),
    Arg("--anywhere", action="store_true", help="clear its binding: runs on any worker of yours get it"),
)


class SecretBind(HubCommand):
    name = "bind"
    help = (
        "bind a secret to other projects, to other workers or pools of yours, or to any worker; its value and the "
        "rest stay"
    )
    arguments = (
        Arg("name", metavar="NAME"),
        Arg(
            "--project",
            action="append",
            metavar="PROJECT",
            help="a project whose runs get it, on which you hold writer, in place of its projects; repeat it for "
            "several; left out, its projects stay",
        ),
    )
    output = returns_object(*SECRET_KEYS, schema="Secret")

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        where = parser.add_mutually_exclusive_group()
        for arg in WHERE:
            where.add_argument(*arg.flags, **arg.options)

    def check(self, args: argparse.Namespace) -> None:
        check_secret_name(args.name)
        if not (args.project or args.worker or args.pool or args.anywhere):
            raise UsageError("give --project, --worker, --pool or --anywhere: the binding that replaces the secret's")

    def run(self, ctx: HubContext) -> Result:
        secret = Secrets.of(ctx).rebind(ctx.args.name, rebinding(ctx.args))
        if ctx.args.json:
            return Result(secret)
        return Result(secret, Table(SECRET_COLUMNS, [secret_row(secret)]))


SECRET_BIND = SecretBind()
