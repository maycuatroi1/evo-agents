"""``evo-agents hub account-pool`` and ``hub agent account-pool``: the account pools of a project."""

from __future__ import annotations

import argparse

from evo_agents.clikit import Arg, Group, Result, Table, Text, UsageError, View, Views, returns_array, returns_object
from evo_agents.hub.accounts import MAX_COOLDOWN_SECONDS, MAX_FAILOVERS, MIN_COOLDOWN_SECONDS, STRATEGIES
from evo_agents.hub.cli.agent.keys import AGENT_KEYS
from evo_agents.hub.cli.base import PROJECT, HubCommand, HubContext, ProjectResource

POOL_KEYS = (
    "id",
    "project",
    "name",
    "created_by",
    "created_at",
    "accounts",
    "agents",
    "strategy",
    "hard_reserve_pct",
    "five_hour_ceiling_pct",
    "cooldown_seconds",
    "failover",
    "max_failovers",
    "is_default",
    "owner",
    "agent",
)
POLICY_FIELDS = (
    "strategy",
    "cooldown_seconds",
    "failover",
    "max_failovers",
    "hard_reserve_pct",
    "five_hour_ceiling_pct",
)
NO_POLICY = (
    "give --strategy, --cooldown, --failover or --no-failover, --max-failovers, --hard-reserve-pct or "
    "--five-hour-ceiling-pct"
)


class AccountPools(ProjectResource):
    collection = "account-pools"

    def list(self) -> list[dict]:
        return self.call("GET")

    def get(self, pool: str) -> dict:
        return self.call("GET", pool)

    def create(self, body: dict) -> dict:
        return self.call("POST", body=body)

    def change(self, pool: str, body: dict) -> dict:
        return self.call("PATCH", pool, body=body)

    def delete(self, pool: str) -> None:
        self.call("DELETE", pool)

    def add(self, pool: str, body: dict) -> dict:
        return self.call("PUT", pool, "accounts", body=body)

    def remove(self, pool: str, account_id) -> dict:
        return self.call("DELETE", pool, "accounts", account_id)


class AgentPools(ProjectResource):
    collection = "agents"

    def attach(self, handle: str, pool: str | None) -> dict:
        return self.call("PUT", handle.removeprefix("@"), "account-pool", body={"account_pool": pool})


def policy_text(pool: dict) -> str:
    strategy = pool.get("strategy", "round-robin")
    if strategy == "quota-pacing":
        reserve, ceiling = pool.get("hard_reserve_pct"), pool.get("five_hour_ceiling_pct")
        strategy = f"{strategy} (reserve {reserve}%, five-hour ceiling {ceiling}%)"
    if "cooldown_seconds" not in pool:
        return strategy
    failover = f"failover up to {pool.get('max_failovers')} times" if pool.get("failover") else "no failover"
    return f"{strategy}, cooldown {pool['cooldown_seconds']}s, {failover}"


def pool_title(pool: dict) -> str:
    if pool.get("is_default"):
        return (
            f"{pool['name']} of project {pool['project']}: the Default pool of {pool.get('owner')}, their own accounts"
        )
    if pool.get("agent"):
        return f"{pool['name']} of project {pool['project']}: the own accounts of @{pool['agent']}"
    agents = ", ".join(f"@{handle}" for handle in pool["agents"]) or "none"
    return f"{pool['name']} of project {pool['project']}: used by {agents}"


def account_state(account: dict) -> str:
    return "paused" if account["paused"] else ("cooling" if account["cooldown_until"] else "ready")


def pool_view(pool: dict) -> View:
    head = Text(pool_title(pool), f"  strategy {policy_text(pool)}")
    rows = [
        (
            a["name"],
            a["kind"],
            a["env_var"] or "-",
            a["provider"],
            f"@{a['agent']}" if a["agent"] else a["owner"] or "-",
            account_state(a),
        )
        for a in pool["accounts"]
    ]
    if not rows:
        return Views(head, Text("  no account yet; `hub account-pool add` puts one in."))
    # Kept for compatibility: the command always printed a trailing "None".
    return Views(head, Table(("ACCOUNT", "KIND", "ENV VAR", "PROVIDER", "OWNER", "STATE"), rows), Text("None"))


def pool_result(pool: dict) -> Result:
    return Result(pool, pool_view(pool))


def policy_body(args: argparse.Namespace) -> dict:
    values = {key: getattr(args, key, None) for key in POLICY_FIELDS}
    return {key: value for key, value in values.items() if value is not None}


POOL = Arg("pool", metavar="POOL", help="the pool's name; default:LOGIN is your Default pool")
POLICY = (
    Arg("--strategy", choices=STRATEGIES, help="how its agents pick among its accounts"),
    Arg(
        "--cooldown",
        dest="cooldown_seconds",
        type=int,
        metavar="SECONDS",
        help=f"{MIN_COOLDOWN_SECONDS} to {MAX_COOLDOWN_SECONDS}: how long an account cools down after a usage limit "
        "that gave no reset time",
    ),
    Arg(
        "--failover",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="whether a run that hits a usage limit goes on with another account",
    ),
    Arg(
        "--max-failovers",
        type=int,
        metavar="N",
        help=f"0 to {MAX_FAILOVERS}: at most how many times a run moves on",
    ),
    Arg(
        "--hard-reserve-pct",
        type=int,
        metavar="PCT",
        help="quota-pacing: the share of a weekly window kept back while another account has more (0 to 100)",
    ),
    Arg(
        "--five-hour-ceiling-pct",
        type=int,
        metavar="PCT",
        help="quota-pacing: the five-hour use above which an account waits while a cooler one is ready (1 to 100)",
    ),
)
ACCOUNT = (
    Arg("name", metavar="NAME", help="the account's name"),
    Arg("--agent", metavar="HANDLE", help="the account is this agent's, not yours"),
)
ONE_POOL = returns_object(*POOL_KEYS, schema="AccountPool")


class PoolList(HubCommand):
    name = "list"
    help = "your Default pool of the project and, for an admin, its account pools and agents' own accounts"
    arguments = (PROJECT,)
    output = returns_array(*POOL_KEYS, schema="AccountPool")

    def run(self, ctx: HubContext) -> Result:
        found = AccountPools.of(ctx).list()
        if not found:
            return Result(found, Text("No account pool yet; `hub account-pool create NAME` makes one."))
        return Result(found, Views(*(pool_view(pool) for pool in found)))


class PoolShow(HubCommand):
    name = "show"
    help = "one account pool: its accounts and the agents that use it"
    arguments = (POOL, PROJECT)
    output = ONE_POOL

    def run(self, ctx: HubContext) -> Result:
        return pool_result(AccountPools.of(ctx).get(ctx.args.pool) or {})


class PoolCreate(HubCommand):
    name = "create"
    help = "make an empty account pool (admin of the project or hub)"
    arguments = (POOL, PROJECT, *POLICY)
    output = ONE_POOL

    def run(self, ctx: HubContext) -> Result:
        return pool_result(AccountPools.of(ctx).create({"name": ctx.args.pool} | policy_body(ctx.args)) or {})


class PoolPolicy(HubCommand):
    name = "policy"
    help = "set the policy of a pool (admin), or of your Default pool default:LOGIN"
    arguments = (POOL, PROJECT, *POLICY)
    output = ONE_POOL

    def check(self, args: argparse.Namespace) -> None:
        if not policy_body(args):
            raise UsageError(NO_POLICY)

    def run(self, ctx: HubContext) -> Result:
        return pool_result(AccountPools.of(ctx).change(ctx.args.pool, policy_body(ctx.args)) or {})


class PoolDelete(HubCommand):
    name = "delete"
    help = "delete an account pool no agent uses; its accounts stay"
    arguments = (POOL, PROJECT)

    def run(self, ctx: HubContext) -> Result:
        AccountPools.of(ctx).delete(ctx.args.pool)
        return Result(None, Text(f"Deleted account pool {ctx.args.pool}: its accounts stay where they are."))


class PoolAdd(HubCommand):
    name = "add"
    help = "put an account of yours, or of an agent with --agent, in the pool"
    arguments = (POOL, PROJECT, *ACCOUNT)
    output = ONE_POOL

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        body = {"name": args.name} | ({"agent": args.agent.removeprefix("@")} if args.agent else {})
        return pool_result(AccountPools.of(ctx).add(args.pool, body))


class PoolRemove(HubCommand):
    name = "remove"
    help = "take an account out of the pool; the account stays"
    arguments = (POOL, PROJECT, *ACCOUNT)
    output = ONE_POOL

    def run(self, ctx: HubContext) -> Result:
        args, pools = ctx.args, AccountPools.of(ctx)
        agent = args.agent.removeprefix("@") if args.agent else None
        found = [a for a in pools.get(args.pool)["accounts"] if a["name"] == args.name and a["agent"] == agent]
        if not found:
            raise UsageError(f"pool {args.pool} holds no account {args.name}")
        return pool_result(pools.remove(args.pool, found[0]["id"]))


class AgentAccountPool(HubCommand):
    name = "account-pool"
    help = "attach an account pool to an agent, or detach it (admin)"
    arguments = (
        Arg("handle", metavar="HANDLE", help="the agent, with or without @"),
        Arg("pool", metavar="POOL", nargs="?", help="the pool's name"),
        Arg("--none", action="store_true", help="detach the agent's pool"),
        PROJECT,
    )
    output = returns_object(*AGENT_KEYS, schema="Agent")

    def check(self, args: argparse.Namespace) -> None:
        if (args.pool is None) == (not args.none):
            raise UsageError("give a POOL, or --none to detach")

    def run(self, ctx: HubContext) -> Result:
        agent = AgentPools.of(ctx).attach(ctx.args.handle, ctx.args.pool)
        said = f"@{agent['handle']} of project {agent['project']} uses account pool {agent['account_pool'] or 'none'}."
        return Result(agent, Text(said))


ACCOUNT_POOL = Group(
    "account-pool",
    "the account pools of a project: the accounts its pool-mode agents use",
    [PoolList(), PoolShow(), PoolCreate(), PoolPolicy(), PoolDelete(), PoolAdd(), PoolRemove()],
)
AGENT_ACCOUNT_POOL = AgentAccountPool()
