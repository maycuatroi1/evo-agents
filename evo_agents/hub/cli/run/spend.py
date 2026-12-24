"""What ``hub run show`` and ``hub run list`` say a run spent: Run's ``spend``, the hub's ledger of its usage reports
(``evo_agents.hub.runs.spend``), as its cost and tokens, then each model's."""

from __future__ import annotations

from decimal import Decimal

SPEND_TOKENS = (("input", "in"), ("cache_read", "cache read"), ("cache_write", "cache write"), ("output", "out"))


def usd(amount) -> str:
    return "-" if amount is None else f"${amount:.4f}" if 0 < amount < 0.01 else f"${amount:.2f}"


def exact(amount: Decimal) -> str:
    text = f"{amount:.6f}".rstrip("0")
    whole, _, decimals = text.partition(".")
    return f"${whole}.{decimals.ljust(2, '0')}"


def page_cost_line(runs: list[dict]) -> str | None:
    if not runs:
        return None
    spends = [run.get("spend") for run in runs]
    priced = [spend for spend in spends if isinstance(spend, dict) and spend.get("cost_usd") is not None]
    head = f"Total of the {len(runs)} run(s) shown on this page, not of the whole list and not a bill"
    if not priced:
        return f"{head}: none of them has a price."
    total = sum((Decimal(str(spend["cost_usd"])) for spend in priced), Decimal(0))
    estimate = (
        "; includes an estimate at list prices"
        if any(spend.get("estimated_usd") is not None for spend in priced)
        else ""
    )
    return f"{head}: {exact(total)} ({len(priced)} of {len(runs)} priced{estimate})."


def cost_of(spend: dict) -> str:
    reported, estimated = spend.get("reported_usd"), spend.get("estimated_usd")
    if reported is not None and estimated:
        return f"{usd(spend.get('cost_usd'))} ({usd(reported)} reported, {usd(estimated)} estimated)"
    if reported is None and estimated is not None:
        return f"{usd(estimated)} estimated at list prices"
    return usd(spend.get("cost_usd"))


def spend_lines(spend) -> list[tuple[str, str]]:
    if not isinstance(spend, dict):
        return []
    tokens = spend.get("tokens") or {}
    parts = ", ".join(f"{name} {tokens.get(key, 0):,}" for key, name in SPEND_TOKENS)
    total = f"{tokens.get('total', 0):,} tokens ({parts}), in {spend.get('sessions')} session(s)"
    lines = [("spend", f"{cost_of(spend)}, {total}")]
    for model in spend.get("models") or ():
        figures = model.get("tokens") or {}
        lines.append(("", f"{model.get('model') or '-'}: {cost_of(model)}, {figures.get('total', 0):,} tokens"))
    return lines
