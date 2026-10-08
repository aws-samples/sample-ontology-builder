"""The shape of a refusal the screen says in the reader's language: `detail` is
{"code", "message", ...fields}, the web maps `code` to its locales and shows `message`
(Korean) when it does not know the code. A new coded refusal is made here."""

from typing import Any

from fastapi import HTTPException


def coded(status: int, code: str, message: str, **fields: Any) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message, **fields})
