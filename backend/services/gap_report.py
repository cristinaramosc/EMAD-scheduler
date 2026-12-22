"""Forats de cada professor i de cada grup, per comparar propostes.

Forat = temps sense activitat entre la primera i l'última del dia. Es descompta
fins a 1 h de dinar (12:30-16:00) i, als grups, el pati de mitja hora.
"""
from __future__ import annotations

try:
    from backend.scheduler_engine.teacher_utils import teacher_names
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.teacher_utils import teacher_names

_LUNCH_START, _LUNCH_END, _LUNCH_MAX = 12 * 60 + 30, 16 * 60, 60
_GROUP_BREAK = 30


def _minutes(start) -> int | None:
    try:
        hour, minute = str(start).split(":")
        return int(hour) * 60 + int(minute)
    except ValueError:
        return None


def _gap_hours(activities, names_of, attribute, ignored=0) -> list:
    days: dict = {}
    for item in activities:
        start = _minutes(item.start)
        if start is None:
            continue
        for name in names_of(getattr(item, attribute)):
            days.setdefault((name, item.day), []).append((start, start + int(item.duration) * 30))
    totals: dict = {}
    for (name, _day), spans in days.items():
        spans.sort()
        end, lunch_left = spans[0][1], _LUNCH_MAX
        for start, stop in spans[1:]:
            gap = start - end
            if gap > 0:
                lunch = max(0, min(start, _LUNCH_END) - max(end, _LUNCH_START))
                lunch = min(lunch, lunch_left)
                lunch_left -= lunch
                gap -= lunch
                if gap > ignored:
                    totals[name] = totals.get(name, 0) + gap
            end = max(end, stop)
    ordered = sorted(totals.items(), key=lambda pair: (-pair[1], pair[0]))
    return [{"name": name, "hours": minutes / 60} for name, minutes in ordered]


def gap_report(activities) -> dict:
    # teacher_names només separa per comes i conserva les majúscules: serveix per als grups.
    teachers = _gap_hours(activities, teacher_names, "teacher")
    groups = _gap_hours(activities, teacher_names, "group", ignored=_GROUP_BREAK)
    return {
        "teachers": teachers,
        "groups": groups,
        "teacher_hours": sum(item["hours"] for item in teachers),
        "group_hours": sum(item["hours"] for item in groups),
    }
