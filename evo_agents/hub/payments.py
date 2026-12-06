"""How a seller's hub is paid for an order, and how a month's revenue splits (plan plugin-market, criterion a7).

No payment gateway runs yet: ``ManualTransfer`` hands the buyer the seller's bank-transfer instructions with the order
number as the reference, and a seller admin marks the order paid with the invoice number once the money arrived. A
gateway plugs in later as another ``PaymentProvider``: ``create`` returns what the buyer is shown and what the order
keeps (``market_orders.payment``), ``status`` what the provider knows of it then, which a job could poll and mark the
order paid with. The seller's routes (``evo_agents.hub.server.seller``) reach the provider through ``provider``.

``split`` divides the revenue of a publisher's plugins: PUBLISHER_PERCENT to the publisher, the rest to evo-agents, in
cents, the publisher's share rounded down, so the two always add up to the revenue.

Standard library only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal
from typing import Protocol

PUBLISHER_PERCENT = 80
CENT = Decimal("0.01")
DEFAULT_INSTRUCTIONS = "Transfer the total to the seller's bank account, with the order number as the reference."


@dataclass(frozen=True)
class Payment:
    provider: str
    reference: str
    instructions: str
    details: dict = field(default_factory=dict)

    def stored(self) -> dict:
        return {"provider": self.provider, "reference": self.reference, **self.details}


class PaymentProvider(Protocol):
    name: str

    def create(self, number: str, usd_total: Decimal, buyer: dict) -> Payment: ...

    def status(self, payment: dict) -> str: ...


@dataclass(frozen=True)
class ManualTransfer:
    instructions: str = DEFAULT_INSTRUCTIONS
    name: str = "manual"

    def create(self, number: str, usd_total: Decimal, buyer: dict) -> Payment:
        text = f"{self.instructions}\nAmount: {usd_total:.2f} USD. Reference: {number}."
        return Payment(self.name, number, text)

    def status(self, payment: dict) -> str:
        return "open"


def provider(instructions: str | None) -> PaymentProvider:
    return ManualTransfer(instructions or DEFAULT_INSTRUCTIONS)


def usd(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT)


def split(gross) -> tuple[Decimal, Decimal]:
    total = usd(gross)
    publisher = (total * PUBLISHER_PERCENT / 100).quantize(CENT, rounding=ROUND_DOWN)
    return publisher, total - publisher
