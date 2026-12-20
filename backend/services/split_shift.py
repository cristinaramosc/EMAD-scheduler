"""Professorat amb jornada partida (pot anar a casa entre el matí i la tarda).

Es marca a Dades acadèmiques, camp `split_shift` del professor. Als altres, el
dia ha de quedar compacte (sense forats, excepte el dinar).
"""
from __future__ import annotations

from typing import Any, Iterable, Set

_TRUE_TEXTS = {"sí", "si", "s", "yes", "true", "1", "x"}


def is_split_shift_value(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().casefold() in _TRUE_TEXTS
    return bool(value)


def split_shift_teacher_names(teachers: Iterable[dict]) -> Set[str]:
    """Noms (en minúscules) del professorat amb jornada partida."""
    return {
        str(teacher.get("name") or "").strip().casefold()
        for teacher in teachers or []
        if teacher.get("name") and is_split_shift_value(teacher.get("split_shift"))
    }
