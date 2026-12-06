"""Request-scoped account identity used to isolate each local account's storage."""
from __future__ import annotations

from contextvars import ContextVar, Token

_current_account_id: ContextVar[str | None] = ContextVar("salih_ai_account_id", default=None)


def get_current_account_id() -> str | None:
    return _current_account_id.get()


def set_current_account_id(account_id: str | None) -> Token:
    return _current_account_id.set(account_id)


def reset_current_account_id(token: Token) -> None:
    _current_account_id.reset(token)
