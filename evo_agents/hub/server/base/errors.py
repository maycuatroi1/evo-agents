"""The errors a domain's service raises, each answered with its HTTP status and the API's error body."""

from __future__ import annotations

from typing import ClassVar

from fastapi import HTTPException


class DomainError(HTTPException):
    status: ClassVar[int] = 400

    def __init__(self, message: str):
        super().__init__(self.status, message)

    @property
    def message(self) -> str:
        return str(self.detail)


class Forbidden(DomainError):
    status = 403


class NotFound(DomainError):
    status = 404


class Conflict(DomainError):
    status = 409


class Unprocessable(DomainError):
    status = 422


def refuse(wrong: list[str]) -> None:
    if wrong:
        raise Unprocessable(f"{'; '.join(wrong)}; nothing changed")
