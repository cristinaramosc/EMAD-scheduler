"""Regla: el FOL d'un grup ha d'anar enganxat a un GPP (abans o després).

Passada final: per a cada FOL solt, reordena les classes del grup en un dia
amb GPP (el FOL pot canviar de dia) sense crear cap conflicte nou.
"""
from __future__ import annotations

from itertools import permutations

try:
    from backend.scheduler_engine.quarter_utils import group_names
    from backend.scheduler_engine.teacher_utils import teacher_names
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.quarter_utils import group_names
    from scheduler_engine.teacher_utils import teacher_names

_MAX_CLUSTERS = 6
_BREAK_GAP = 1  # mitja hora de pati entre FOL i GPP encara compta com a enganxat


def _is_fol(activity) -> bool:
    return str(activity.subject or "").strip().casefold().startswith("fol")


def _is_gpp(activity) -> bool:
    return str(activity.subject or "").strip().casefold().startswith("gpp")


def _groups(activity) -> set:
    return set(group_names(activity.group))


def _attached(fol, activities, hours) -> bool:
    start = hours[fol.start]
    end = start + int(fol.duration)
    for other in activities:
        if not _is_gpp(other) or other.day != fol.day or not (_groups(other) & _groups(fol)):
            continue
        other_start = hours[other.start]
        other_end = other_start + int(other.duration)
        if 0 <= other_start - end <= _BREAK_GAP or 0 <= start - other_end <= _BREAK_GAP:
            return True
    return False


def _needs_gpp(fol, activities) -> bool:
    return any(_is_gpp(item) and _groups(item) & _groups(fol) for item in activities)


def detached_fol(activities, hour_names) -> list:
    """FOL d'un grup que fa GPP però que no en té cap al costat."""
    hours = {name: index for index, name in enumerate(hour_names)}
    return [
        item for item in activities
        if _is_fol(item) and item.start in hours and _needs_gpp(item, activities)
        and not _attached(item, activities, hours)
    ]


def _clusters(items, hours) -> list:
    """Agrupa les activitats que se solapen (parelles 1Q/2Q): es mouen juntes."""
    clusters = []
    for item in sorted(items, key=lambda a: hours[a.start]):
        start, end = hours[item.start], hours[item.start] + int(item.duration)
        if clusters and start < clusters[-1][1]:
            clusters[-1][1] = max(clusters[-1][1], end)
            clusters[-1][2].append((item, start - clusters[-1][0]))
        else:
            clusters.append([start, end, [(item, 0)]])
    return clusters


def _teacher_gaps(activities, hours) -> int:
    days = {}
    for item in activities:
        if item.start not in hours:
            continue
        slots = range(hours[item.start], hours[item.start] + int(item.duration))
        for name in teacher_names(item.teacher):
            days.setdefault((name, item.day), set()).update(slots)
    return sum(max(used) - min(used) + 1 - len(used) for used in days.values())


def attach_fol_to_gpp(activities, hour_names, conflict_keys, group_gaps) -> int:
    """Modifica `activities` in situ. Retorna quants FOL s'han enganxat.

    `conflict_keys(activities)` dona el conjunt de conflictes de l'horari i
    `group_gaps(activities)` el nombre de forats de grup: cap dels dos pot
    empitjorar.
    """
    hours = {name: index for index, name in enumerate(hour_names)}
    attached = 0
    for fol in detached_fol(activities, hour_names):
        if fol.fixed or len(_groups(fol)) != 1:
            continue
        groups = _groups(fol)
        baseline = conflict_keys(activities)
        gaps_before = group_gaps(activities)
        original = [(item, item.day, item.start) for item in activities]
        best = None
        gpp_days = {a.day for a in activities if _is_gpp(a) and _groups(a) & groups}
        for day in sorted(gpp_days):
            day_items = [a for a in activities if a is not fol and a.day == day and _groups(a) & groups]
            movable = [
                a for a in day_items
                if not a.fixed and _groups(a) == groups and a.start in hours
                and str(a.subject or "").strip().casefold() != "descans"
            ]
            immovable = [a for a in day_items if a not in movable and a.start in hours]
            clusters = _clusters(movable, hours)
            if not clusters or len(clusters) >= _MAX_CLUSTERS:
                continue
            blocked = set()
            for item in immovable:
                blocked.update(range(hours[item.start], hours[item.start] + int(item.duration)))
            first = clusters[0][0]
            units = [(end - start, members) for start, end, members in clusters]
            units.append((int(fol.duration), [(fol, 0)]))
            for order in permutations(range(len(units))):
                cursor, placed = first, []
                for index in order:
                    length, members = units[index]
                    while blocked & set(range(cursor, cursor + length)):
                        cursor += 1
                    if cursor + length > len(hour_names):
                        break
                    placed.extend((member, cursor + offset) for member, offset in members)
                    cursor += length
                else:
                    for member, start in placed:
                        member.day, member.start = day, hour_names[start]
                    if _attached(fol, activities, hours) and group_gaps(activities) <= gaps_before:
                        moved = sum((i.day, i.start) != (d, s) for i, d, s in original)
                        score = (_teacher_gaps(activities, hours), moved)
                        if (best is None or score < best[0]) and not (conflict_keys(activities) - baseline):
                            best = (score, [(i, i.day, i.start) for i in activities])
                    for item, old_day, old_start in original:
                        item.day, item.start = old_day, old_start

        if best is None:
            fol_start = hours[fol.start]
            fol_end = fol_start + int(fol.duration)
            for gpp in activities:
                if (
                    not _is_gpp(gpp)
                    or gpp.fixed
                    or _groups(gpp) != groups
                    or gpp.start not in hours
                    or gpp.day == fol.day
                ):
                    continue

                original_day, original_start = gpp.day, gpp.start
                duration = int(gpp.duration)
                for gap in range(_BREAK_GAP + 1):
                    candidate_starts = (
                        fol_start - gap - duration,
                        fol_end + gap,
                    )
                    for start in candidate_starts:
                        if start < 0 or start + duration > len(hour_names):
                            continue

                        gpp.day, gpp.start = fol.day, hour_names[start]
                        if (
                            _attached(fol, activities, hours)
                            and group_gaps(activities) <= gaps_before
                            and not (conflict_keys(activities) - baseline)
                        ):
                            moved = sum((item.day, item.start) != (day, slot) for item, day, slot in original)
                            score = (_teacher_gaps(activities, hours), moved)
                            if best is None or score < best[0]:
                                best = (score, [(item, item.day, item.start) for item in activities])
                        gpp.day, gpp.start = original_day, original_start

        if best is not None:
            for item, day, start in best[1]:
                item.day, item.start = day, start
            attached += 1
    return attached
