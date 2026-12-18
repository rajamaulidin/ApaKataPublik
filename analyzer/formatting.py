"""Shared Indonesian number formatting helpers (dot thousands, comma decimals)."""

from __future__ import annotations


def fmt_id_int(value: int | None) -> str:
    return f"{int(value or 0):,}".replace(",", ".")


def fmt_id_dec(value: float | int | None, places: int = 2) -> str:
    if value is None:
        return "-"
    return f"{float(value):.{places}f}".replace(".", ",")
