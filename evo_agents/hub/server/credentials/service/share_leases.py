"""Which secrets a run may be leased: its dispatcher's own and those shared with it (docs/credentials.md)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import and_, distinct, exists, func, literal, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.account_providers import MODEL_ENV_VARS
from evo_agents.hub.credentials.core import LEASED_KINDS
from evo_agents.hub.credentials.shares import ALL, UNIT, USER
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.accounts.models.oauth import OAUTH_ENV_VAR
from evo_agents.hub.server.accounts.repository import views as account_views
from evo_agents.hub.server.kg.repository import shared_pool as kg_shared_pool
from evo_agents.hub.server.orgs.repository import chart as org_store
from evo_agents.hub.server.workers.repository import placement as worker_placement
from evo_agents.hub.tables import core as tables

ESTIMATE_USD = Decimal("1.00")
MIN_ESTIMATE_USD = Decimal("0.01")


@dataclass(frozen=True)
class Refusal:
    share_id: int
    kind: str
    env_var: str | None
    url_prefix: str | None
    text: str


def _secret_columns():
    s = tables.secrets
    return (
        s.c.id,
        s.c.name,
        s.c.kind,
        s.c.env_var,
        s.c.url_prefix,
        s.c.username,
        s.c.sealed,
        s.c.nonce,
        s.c.key_id,
        s.c.expires_at,
        s.c.environment,
        s.c.owner_id,
        s.c.owner_only,
    )


def _live(refreshable: bool):
    s, a = tables.secrets, tables.accounts.alias("signed_in")
    live = s.c.expires_at > func.now()
    if refreshable:
        signed_in = exists().where(a.c.secret_id == s.c.id, a.c.oauth_sealed.is_not(None))
        live = or_(live, and_(s.c.kind == "env", s.c.env_var == OAUTH_ENV_VAR, signed_in))
    return or_(s.c.expires_at.is_(None), live)


def _on_worker(project_id: int, worker_id: int):
    s, b = tables.secrets, tables.secret_bindings
    return exists().where(
        b.c.secret_id == s.c.id, b.c.project_id == project_id, worker_placement.bound_here(b, worker_id)
    )


def own_secrets(owner_id: int, project_id: int, worker_id: int, *, lock: bool, refreshable: bool = False):
    s, b = tables.secrets, tables.secret_bindings
    bound = exists().where(
        b.c.secret_id == s.c.id,
        b.c.project_id == project_id,
        worker_placement.bound_on(b, worker_id),
    )
    statement = (
        select(*_secret_columns(), _on_worker(project_id, worker_id).label("on_worker"))
        .where(
            s.c.owner_id == owner_id,
            s.c.kind.in_(LEASED_KINDS),
            s.c.deleted_at.is_(None),
            _live(refreshable),
            bound,
        )
        .order_by(s.c.name)
    )
    return statement.with_for_update(read=True, of=s) if lock else statement


def pool_logins(owner_id: int, pool_id: int, *, lock: bool, refreshable: bool = False):
    s, b = tables.secrets, tables.secret_bindings
    statement = (
        select(*_secret_columns(), literal(True).label("on_worker"))
        .where(
            s.c.owner_id == owner_id,
            s.c.kind == "env",
            s.c.env_var.in_(MODEL_ENV_VARS),
            s.c.deleted_at.is_(None),
            _live(refreshable),
            exists().where(b.c.secret_id == s.c.id, b.c.pool_id == pool_id),
        )
        .order_by(s.c.name)
    )
    return statement.with_for_update(read=True, of=s) if lock else statement


async def kg_pool_logins(
    conn: AsyncConnection, run, worker_id: int, rows: list, *, lock: bool, refreshable: bool = False
) -> list:
    if any(row.kind == "env" and row.env_var in MODEL_ENV_VARS for row in rows):
        return []
    shared = await kg_shared_pool.holding(conn, run.id, worker_id)
    if shared is None:
        return []
    found = await conn.execute(pool_logins(shared.owner_id, shared.pool_id, lock=lock, refreshable=refreshable))
    return [row for row in found if run.allows(row.name)]


async def grantee_clause(conn: AsyncConnection, principal_id: int):
    chart, today = await org_store.load(conn), await org_store.today(conn)
    seat = chart.primary_seat(principal_id, today)
    units = []
    if seat is not None and not chart.ended(seat, today):
        units = [
            unit.id
            for unit in chart.ancestors(seat.unit_id)
            if unit.archived_at is None and (unit.ends_on is None or unit.ends_on >= today)
        ]
    cs = tables.credential_shares
    return or_(
        cs.c.grantee_kind == ALL,
        and_(cs.c.grantee_kind == USER, cs.c.grantee_user_id == principal_id),
        and_(cs.c.grantee_kind == UNIT, cs.c.grantee_unit_id.in_(units)),
    )


async def _grantees(conn: AsyncConnection, run):
    clause = await grantee_clause(conn, run.principal)
    if run.owner_id == run.principal:
        return clause
    return or_(clause, await grantee_clause(conn, run.owner_id))


def resume_chain(run_id: int):
    r = tables.runs
    chain = select(r.c.id, r.c.resume_of_run_id).where(r.c.id == run_id).cte("resumed_from", recursive=True)
    earlier = r.alias("earlier")
    chain = chain.union_all(
        select(earlier.c.id, earlier.c.resume_of_run_id).join_from(
            earlier, chain, earlier.c.id == chain.c.resume_of_run_id
        )
    )
    return select(chain.c.id)


def for_run(run_id: int):
    cs = tables.credential_shares
    return or_(cs.c.run_id.is_(None), cs.c.run_id.in_(resume_chain(run_id)))


def carried_secrets(run, worker_id: int, *, lock: bool, refreshable: bool = False):
    s, cl, cs = tables.secrets, tables.credential_leases, tables.credential_shares
    statement = (
        select(
            *_secret_columns(),
            _on_worker(run.project_id, worker_id).label("on_worker"),
            cl.c.share_id,
            literal(False).label("for_run"),
        )
        .join_from(cl, s, s.c.id == cl.c.secret_id)
        .outerjoin(cs, cs.c.id == cl.c.share_id)
        .where(
            cl.c.run_id.in_(resume_chain(run.id)),
            cl.c.run_id != run.id,
            cl.c.provider == "secret",
            cl.c.principal_id == run.principal,
            s.c.kind.in_(LEASED_KINDS),
            s.c.deleted_at.is_(None),
            _live(refreshable),
            or_(
                and_(cl.c.share_id.is_(None), s.c.owner_id == run.owner_id),
                and_(cl.c.share_id.is_not(None), live_share()),
            ),
        )
        .order_by(s.c.name, s.c.id, cl.c.share_id)
    )
    return statement.with_for_update(read=True, of=s) if lock else statement


def live_share():
    cs = tables.credential_shares
    return and_(cs.c.revoked_at.is_(None), or_(cs.c.expires_at.is_(None), cs.c.expires_at > func.now()))


async def shared_secrets(
    conn: AsyncConnection, run, worker_id: int, *, lock: bool, refreshable: bool = False, kinds=LEASED_KINDS
) -> tuple[list, list[Refusal]]:
    s, b, cs, csp, a = (
        tables.secrets,
        tables.secret_bindings,
        tables.credential_shares,
        tables.credential_share_projects,
        tables.accounts,
    )
    statement = (
        select(
            *_secret_columns(),
            _on_worker(run.project_id, worker_id).label("on_worker"),
            cs.c.id.label("share_id"),
            cs.c.run_id.is_not(None).label("for_run"),
            (cs.c.grantee_kind == ALL).label("for_project"),
            cs.c.usage_ceiling_pct,
            cs.c.max_running,
            cs.c.budget_usd,
            a.c.last_usage,
            a.c.paused_at.is_not(None).label("paused"),
            func.coalesce(a.c.cooldown_until > func.now(), False).label("cooling"),
        )
        .join_from(cs, s, s.c.id == cs.c.secret_id)
        .outerjoin(a, a.c.secret_id == s.c.id)
        .where(
            live_share(),
            ~s.c.owner_only,
            for_run(run.id),
            exists().where(csp.c.share_id == cs.c.id, csp.c.project_id == run.project_id),
            await _grantees(conn, run),
            s.c.owner_id != run.owner_id,
            s.c.kind.in_(kinds),
            s.c.deleted_at.is_(None),
            _live(refreshable),
            or_(cs.c.run_id.is_not(None), exists().where(b.c.secret_id == s.c.id, b.c.project_id == run.project_id)),
        )
        .order_by(s.c.name, s.c.id, cs.c.run_id.is_(None), cs.c.id)
    )
    rows = (await conn.execute(statement.with_for_update(read=True, of=(s, cs)) if lock else statement)).all()
    if not rows:
        return [], []
    cl = tables.credential_leases
    held = select(cl.c.share_id).where(cl.c.run_id == run.id, cl.c.share_id.is_not(None), cl.c.revoked_at.is_(None))
    kept = set((await conn.execute(held)).scalars())
    lent, refused, seen = [], [], set()
    for row in rows:
        if row.id in seen:
            continue
        why = None if row.share_id in kept else await _refusal(conn, run.id, row)
        if why is None:
            seen.add(row.id)
            lent.append(row)
        else:
            refused.append(Refusal(row.share_id, row.kind, row.env_var, row.url_prefix, why))
    return lent, [refusal for refusal in refused if refusal.share_id not in {row.share_id for row in lent}]


def _when(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def peak_usage(usage, now: datetime) -> float | None:
    if not isinstance(usage, dict):
        return None
    found: list[float] = []
    windows = usage.get("windows")
    for window in [usage, *(windows.values() if isinstance(windows, dict) else [])]:
        if not isinstance(window, dict):
            continue
        value, resets = window.get("utilization"), _when(window.get("resets_at"))
        if isinstance(value, int | float) and not isinstance(value, bool) and (resets is None or resets > now):
            found.append(float(round(min(max(value, 0.0), 1.0) * 100)))
    return max(found, default=None)


def _holders(share_id: int, run_id: int):
    cl, r = tables.credential_leases, tables.runs
    return (
        select(func.count(distinct(cl.c.run_id)))
        .join_from(cl, r, r.c.id == cl.c.run_id)
        .where(
            cl.c.share_id == share_id,
            cl.c.revoked_at.is_(None),
            cl.c.run_id != run_id,
            r.c.state.in_(runs.HELD_STATES),
        )
    )


def _spent(share_id: int, run_id: int):
    cl, r = tables.credential_leases, tables.runs
    took = (
        select(cl.c.run_id)
        .where(cl.c.share_id == share_id, cl.c.run_id != run_id)
        .group_by(cl.c.run_id)
        .having(func.min(cl.c.issued_at) >= account_views.month_start())
        .subquery()
    )
    cost = account_views.usage_cost(r.c.usage)
    return select(
        func.coalesce(func.sum(cost), 0).label("spent"),
        func.count().filter(cost > 0).label("costed"),
        func.count().filter(cost <= 0, r.c.state.in_(runs.HELD_STATES)).label("pending"),
    ).join_from(took, r, r.c.id == took.c.run_id)


def estimate(spent: Decimal, costed: int) -> Decimal:
    mean = spent / costed if costed else ESTIMATE_USD
    return max(mean, MIN_ESTIMATE_USD)


def _money(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'))} USD"


async def _refusal(conn: AsyncConnection, run_id: int, row) -> str | None:
    share = f"share {row.share_id}"
    if row.paused:
        return f"{share} lends nothing now: its owner paused the account"
    if row.cooling:
        return f"{share} lends nothing now: the account cools down, and its owner's runs go first"
    peak = peak_usage(row.last_usage, datetime.now(UTC))
    if row.usage_ceiling_pct is not None and peak is not None and peak >= row.usage_ceiling_pct:
        return (
            f"{share} lends nothing now: the account's usage is {peak:g}%, at or above the share's ceiling of "
            f"{row.usage_ceiling_pct}%"
        )
    if row.max_running is not None:
        holding = (await conn.execute(_holders(row.share_id, run_id))).scalar_one()
        if holding >= row.max_running:
            return f"{share} lends nothing now: {holding} runs hold it, the most it allows"
    if row.budget_usd is not None:
        spent, costed, pending = (await conn.execute(_spent(row.share_id, run_id))).one()
        each = estimate(Decimal(spent), costed)
        total = Decimal(spent) + each * (pending + 1)
        if total > row.budget_usd:
            return (
                f"{share} lends nothing now: its runs this month cost {_money(Decimal(spent))}, with "
                f"{pending + 1} run(s) estimated at {_money(each)} each that makes {_money(total)}, over its budget "
                f"of {_money(row.budget_usd)}"
            )
    return None


async def note_refusals(conn: AsyncConnection, run_id: int, refused: list[Refusal], env_vars, missing) -> None:
    from evo_agents.hub.credentials.core import matches
    from evo_agents.hub.server.runs.service.state import write_event

    for refusal in refused:
        if refusal.kind == "env" and refusal.env_var in env_vars:
            continue
        if refusal.kind == "git" and not any(origin and matches(refusal.url_prefix, origin) for origin in missing):
            continue
        body = {"text": refusal.text, "share_id": refusal.share_id}
        if refusal.env_var is not None:
            body["env_var"] = refusal.env_var
        await write_event(conn, run_id, body)


async def end_unlent(conn: AsyncConnection, run_id: int, worker_id: int, lent: set[int]) -> int:
    cl = tables.credential_leases
    statement = (
        update(cl)
        .where(
            cl.c.run_id == run_id,
            cl.c.worker_id == worker_id,
            cl.c.provider != "gateway",
            cl.c.share_id.not_in(lent) if lent else cl.c.share_id.is_not(None),
            cl.c.revoked_at.is_(None),
        )
        .values(revoked_at=func.now())
    )
    return (await conn.execute(statement)).rowcount


async def end_share_leases(conn: AsyncConnection, share_id: int) -> int:
    cl = tables.credential_leases
    statement = update(cl).where(cl.c.share_id == share_id, cl.c.revoked_at.is_(None)).values(revoked_at=func.now())
    return (await conn.execute(statement)).rowcount


async def end_lapsed(conn: AsyncConnection) -> int:
    cl, cs = tables.credential_leases, tables.credential_shares
    lapsed = select(cs.c.id).where(~live_share())
    statement = update(cl).where(cl.c.share_id.in_(lapsed), cl.c.revoked_at.is_(None)).values(revoked_at=func.now())
    return (await conn.execute(statement)).rowcount
