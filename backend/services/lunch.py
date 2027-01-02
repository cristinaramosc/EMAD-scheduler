"""Dinar del professorat: 1 h lliure entre les 12:00 i les 16:00.

L'ha de tenir qui, el mateix dia, fa classe a un grup de matí i a un de tarda,
i qui fa classe el dimecres a la tarda (a qualsevol grup). Per fer-li lloc només es
canvien hores dins del mateix dia: mai es canvia el dia de cap activitat.
"""
from __future__ import annotations

try:
    from backend.scheduler_engine.models.activity import Activity
    from backend.scheduler_engine.quarter_utils import group_names, quarter_suffix
    from backend.scheduler_engine.teacher_utils import teacher_names
    from backend.scheduler_engine.subject_utils import is_non_class_subject
    from backend.services.coordination_meetings import is_joint_coordination_subject
    from backend.services.linked_activities import linked_partners, move_linked
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.models.activity import Activity
    from scheduler_engine.quarter_utils import group_names, quarter_suffix
    from scheduler_engine.teacher_utils import teacher_names
    from scheduler_engine.subject_utils import is_non_class_subject
    from services.coordination_meetings import is_joint_coordination_subject
    from services.linked_activities import linked_partners, move_linked

MORNING_GROUPS = {"1r apgi", "2n apgi", "pfi", "1r com", "2n com"}
AFTERNOON_GROUPS = {"comú", "gp", "gi"}
_WEDNESDAY = {"dimecres", "wednesday"}
_BUDGET = 600


def _subject(item):
    return str(item.subject or "").strip().casefold()


def _groups(item):
    return {name.strip().casefold() for name in group_names(item.group)}


def _minutes(value):
    hours, minutes = str(value).split(":")[:2]
    return int(hours) * 60 + int(minutes)


def _day_of(activities, teacher, day):
    return [
        a for a in activities
        if a.day == day and teacher in teacher_names(a.teacher) and a.start
    ]


def _needs_lunch(items, day):
    for quarter in ("1q", "2q"):
        classes = [a for a in items if quarter_suffix(a.subject) in (None, quarter)]
        groups = set().union(*(_groups(a) for a in classes)) if classes else set()
        if groups & MORNING_GROUPS and groups & AFTERNOON_GROUPS:
            return True
    return day.strip().casefold() in _WEDNESDAY and any(
        _groups(a) and not is_non_class_subject(a.subject)
        and (_minutes(a.start) >= 14 * 60 or _minutes(a.start) + int(a.duration) * 30 > 15 * 60)
        for a in items
    )


def _required(activities):
    days = sorted({(t, a.day) for a in activities if a.start for t in teacher_names(a.teacher)})
    return [(t, d) for t, d in days if _needs_lunch(_day_of(activities, t, d), d)]


def _is_lunch(item, hours):
    start = hours.get(item.start, -1)
    return (
        _subject(item) == "dinar" and int(item.duration) >= 2
        and hours["12:00"] <= start and start + int(item.duration) <= hours["16:00"]
    )


def missing_lunches(activities, hour_names):
    """(professor, dia) que han de dinar i no tenen el bloc "Dinar" lliure."""
    hours = {name: index for index, name in enumerate(hour_names)}
    missing = []
    for teacher, day in _required(activities):
        items = _day_of(activities, teacher, day)
        if not any(
            _is_lunch(lunch, hours) and not any(
                other is not lunch and _overlaps(other, hours[lunch.start], int(lunch.duration), hours)
                for other in items
            )
            for lunch in items
        ):
            missing.append((teacher, day))
    return missing


def affected_days(activities, ids):
    """(professor, dia) de les activitats que l'usuari acaba de moure."""
    return {(t, a.day) for a in activities if a.id in ids for t in teacher_names(a.teacher)}


def lunch_warnings(activities, hour_names):
    return [
        f"No es compleix: {teacher} no té hora de dinar ({day})."
        for teacher, day in missing_lunches(activities, hour_names)
    ]


def _overlaps(item, start, length, hours):
    first = hours.get(item.start, -1)
    return first >= 0 and first < start + length and start < first + int(item.duration)


def _group_gaps(activities, hours):
    slots = {}
    for item in activities:
        if item.start not in hours:
            continue
        for group in _groups(item):
            for quarter in ("1q", "2q"):
                if quarter_suffix(item.subject) in (None, quarter):
                    first = hours[item.start]
                    slots.setdefault((group, item.day, quarter), set()).update(
                        range(first, first + int(item.duration))
                    )
    return sum(max(used) - min(used) + 1 - len(used) for used in slots.values())


def _immovable(item):
    subject = _subject(item)
    return (
        bool(getattr(item, "fixed", False))
        or subject.startswith("reuni")
        or is_joint_coordination_subject(item.subject)
        or (subject == "coordinació" and item.day.strip().casefold() in _WEDNESDAY and item.start == "15:00")
    )


def _make_room(activities, lunch, hour_names, conflict_keys, baseline, gaps, pairs):
    """Recol·loca, dins del dia, el que trepitja el dinar. True si ho aconsegueix."""
    hours = {name: index for index, name in enumerate(hour_names)}
    lunch_start = hours[lunch.start]
    teacher, day = lunch.teacher, lunch.day
    budget = [_BUDGET]

    def blockers():
        return [
            a for a in _day_of(activities, teacher, day)
            if a is not lunch and _overlaps(a, lunch_start, 2, hours)
        ]

    def moves(item):
        """Possibles canvis: moure l'activitat o desplaçar tot el dia d'un grup."""
        first = hours[item.start]
        for start in sorted(range(len(hour_names)), key=lambda s: abs(s - first)):
            if start != first and start + int(item.duration) <= len(hour_names):
                yield [(item, start)]
        for group in _groups(item):
            chain = [a for a in activities if a.day == day and a.start in hours and group in _groups(a)]
            for shift in (-1, 1, -2, 2, -3, 3, -4, 4):
                if all(0 <= hours[a.start] + shift <= len(hour_names) - int(a.duration) for a in chain):
                    yield [(a, hours[a.start] + shift) for a in chain]

    def search(depth):
        pending = blockers()
        if not pending:
            budget[0] -= 1
            return _group_gaps(activities, hours) <= gaps and not (conflict_keys(activities) - baseline)
        if depth >= 4 or _immovable(pending[0]):
            return False
        for change in moves(pending[0]):
            if budget[0] <= 0:
                return False
            if any(_immovable(a) for a, _ in change):
                continue
            saved = [(a, a.start) for a in activities]
            for item, start in change:
                links = [
                    pair for pair in linked_partners(activities, item, hour_names, pairs)
                    if not _immovable(pair[0])
                ]
                item.start = hour_names[start]
                move_linked(links, item.day, item.start, hour_names)
            progressed = not any(_overlaps(a, lunch_start, 2, hours) for a, _ in change)
            if progressed and search(depth + 1):
                return True
            budget[0] -= 0 if progressed else 1
            for item, start in saved:
                item.start = start
        return False

    return search(0)


def ensure_lunches(activities, hour_names, conflict_keys, pairs=(), only=None):
    """Modifica la llista `activities` (afegeix el "Dinar" i, si cal, canvia
    hores dins del dia). Amb `only` (conjunt de (professor, dia)) no toca ningú més.
    Retorna tots els (professor, dia) que encara no tenen dinar."""
    hours = {name: index for index, name in enumerate(hour_names)}
    for teacher, day in missing_lunches(activities, hour_names):
        if only is not None and (teacher, day) not in only:
            continue
        previous = [a for a in _day_of(activities, teacher, day) if _subject(a) == "dinar"]
        for item in previous:
            activities.remove(item)
        baseline = conflict_keys(activities)
        gaps = _group_gaps(activities, hours)
        lunch = Activity(
            id=max((a.id for a in activities), default=0) + 1, teacher=teacher,
            subject="Dinar", group="", room="", day=day, start="13:00", duration=2,
        )
        activities.append(lunch)
        starts = [hours[h] for h in ("13:00", "13:30", "12:30", "14:00", "12:00", "14:30", "15:00") if h in hours]
        # Primer les franges ja lliures; després, les que obliguen a moure menys.
        starts.sort(key=lambda s: sum(
            _overlaps(a, s, 2, hours) for a in _day_of(activities, teacher, day) if a is not lunch
        ))
        for start in starts:
            lunch.start = hour_names[start]
            if _make_room(activities, lunch, hour_names, conflict_keys, baseline, gaps, pairs):
                break
        else:
            activities.remove(lunch)
            activities.extend(previous)
    return missing_lunches(activities, hour_names)


def lunch_broken(classes, day_name, hour_names) -> bool:
    """Per al generador: `classes` són les classes d'un professor en un dia,
    com a (grups, quadrimestre o None, franja inicial, franja final). Cert si ha
    de dinar i no li queda cap hora lliure entre les 12:00 i les 16:00."""
    hours = {name: index for index, name in enumerate(hour_names)}
    if "12:00" not in hours or "16:00" not in hours:
        return False
    first, last = hours["12:00"], hours["16:00"] - 2
    if any(all(end <= w or start >= w + 2 for _g, _q, start, end in classes) for w in range(first, last + 1)):
        return False
    for quarter in ("1q", "2q"):
        groups = set().union(*(g for g, q, _s, _e in classes if q in (None, quarter)), set())
        if groups & MORNING_GROUPS and groups & AFTERNOON_GROUPS:
            return True
    return day_name.strip().casefold() in _WEDNESDAY and any(
        g and (start >= hours.get("14:00", 10**6) or end > hours.get("15:00", 10**6))
        for g, _q, start, end in classes
    )
