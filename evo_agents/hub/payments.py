"""How a seller's hub is paid for an order, and how a month's revenue splits between publisher and platform.
Standard library only (docs/market.md, Revenue and payouts)."""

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
