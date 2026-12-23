"""Les assignatures compartides GI+GP van a principi o a final de dia.

Passada final: si una compartida queda enmig del dia, reordena les classes
d'aquell dia (amb la seva parella 1Q/2Q) sense crear cap conflicte nou.
"""
from __future__ import annotations

from itertools import permutations, product

try:
    from backend.scheduler_engine.teacher_utils import teacher_names
    from backend.services.fol_gpp import _clusters, _groups, _teacher_gaps, detached_fol
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.teacher_utils import teacher_names
    from services.fol_gpp import _clusters, _groups, _teacher_gaps, detached_fol

_SHARED = {"gi", "gp"}
_MAX_COMBINATIONS = 20000


def _span(item, hours):
    return hours[item.start], hours[item.start] + int(item.duration)


def mid_day_shared(activities, hour_names) -> list:
    """Compartides GI+GP amb classes abans i després per a algun dels dos grups."""
    hours = {name: index for index, name in enumerate(hour_names)}
    found = []
    for item in activities:
        if _groups(item) != _SHARED or item.start not in hours:
            continue
        start, end = _span(item, hours)
        for group in _SHARED:
            others = [
                _span(a, hours) for a in activities
                if a.day == item.day and group in _groups(a) and a.start in hours
                and str(a.subject or "").strip().casefold() != "descans"
            ]
            # La parella 1Q/2Q que se solapa no compta: només classes abans i després.
            if any(e <= start for _, e in others) and any(s >= end for s, _ in others):
                found.append(item)
                break
    return found


def _split_subjects(items, hours) -> int:
    """Vegades que una mateixa assignatura queda partida dins el dia d'un grup."""
    count = 0
    for group in _SHARED:
        names = [str(a.subject) for a in sorted(items, key=lambda a: hours[a.start]) if group in _groups(a)]
        blocks = sum(1 for i, name in enumerate(names) if i == 0 or names[i - 1] != name)
        count += blocks - len(set(names))
    return count


def _layout(units, order, first, blocked, last_slot):
    """Col·loca les unitats seguides a partir de `first`, saltant el que és fix."""
    cursor, placed = first, []
    for index in order:
        length, members = units[index]
        while blocked & set(range(cursor, cursor + length)):
            cursor += 1
        if cursor + length > last_slot:
            return None
        placed.extend((member, cursor + offset) for member, offset in members)
        cursor += length
    return placed


def _day_options(group, day_items, shared_block, hours, last_slot):
    """Ordres possibles del dia d'un grup, amb el bloc compartit (si n'hi ha) a part."""
    own = [a for a in day_items if _groups(a) == {group}]
    movable = [a for a in own if not a.fixed and str(a.subject or "").strip().casefold() != "descans"]
    blocked = set()
    for item in day_items:
        if item not in movable and item not in shared_block:
            blocked.update(range(*_span(item, hours)))
    return movable, blocked


def move_shared_to_day_edges(activities, hour_names, conflict_keys, group_gaps) -> int:
    """Modifica `activities` in situ i retorna quantes compartides s'han mogut."""
    hours = {name: index for index, name in enumerate(hour_names)}
    last_slot = len(hour_names)
    moved_count = 0
    for target in list(mid_day_shared(activities, hour_names)):
        if target not in mid_day_shared(activities, hour_names) or target.fixed:
            continue
        day = target.day
        day_items = [a for a in activities if a.day == day and a.start in hours]
        start, end = _span(target, hours)
        # La compartida i la seva parella 1Q/2Q (a la mateixa franja) van juntes.
        block = [
            a for a in day_items
            if not a.fixed and _groups(a) & _SHARED and _span(a, hours)[0] < end and _span(a, hours)[1] > start
        ]
        block_start = min(hours[a.start] for a in block)
        length = max(_span(a, hours)[1] for a in block) - block_start
        unit = (length, [(a, hours[a.start] - block_start) for a in block])

        sides = []  # per a cada grup: (primera franja, unitats, bloquejades)
        for group in sorted(_SHARED):
            items = [a for a in day_items if group in _groups(a)]
            movable, blocked = _day_options(group, items, block, hours, last_slot)
            movable = [a for a in movable if a not in block]
            units = [(e - s, members) for s, e, members in _clusters(movable, hours)]
            sides.append((min(hours[a.start] for a in items), units, blocked))

        # Altres grups que comparteixen professor aquell dia: potser s'han de reordenar.
        teachers = {t for a in day_items if _groups(a) & _SHARED for t in teacher_names(a.teacher)}
        others = sorted({
            g for a in day_items if not _groups(a) & _SHARED and set(teacher_names(a.teacher)) & teachers
            for g in _groups(a)
        })
        for group in others:
            items = [a for a in day_items if group in _groups(a)]
            movable, blocked = _day_options(group, items, [], hours, last_slot)
            units = [(e - s, members) for s, e, members in _clusters(movable, hours)]
            if units:
                sides.append((min(hours[a.start] for a in items), units, blocked))

        original = [(a, a.day, a.start) for a in activities]
        candidates = []
        for at_end in (True, False):
            options = []
            for position, (first, units, blocked) in enumerate(sides):
                shared_side = position < 2
                all_units = units + [unit] if shared_side else units
                found = []
                for order in permutations(range(len(units))):
                    if shared_side:
                        order = (*order, len(units)) if at_end else (len(units), *order)
                    # Un grup amb la compartida pot començar més tard, si cal perquè
                    # quadri amb l'altre (s'hi prefereix sempre l'inici més aviat).
                    for begin in range(first, last_slot) if shared_side and at_end else (first,):
                        placed = _layout(all_units, order, begin, blocked, last_slot)
                        if placed is not None and placed not in found:
                            found.append(placed)
                options.append(found)
            total = 1
            for found in options:
                total *= len(found)
            if not total or total > _MAX_COMBINATIONS:
                continue
            for combo in product(*options):
                positions = {}
                if any(positions.setdefault(id(a), s) != s for placed in combo for a, s in placed):
                    continue  # els dos grups no coincideixen en l'hora de la compartida
                new = [(a, positions.get(id(a), hours[a.start])) for a in day_items]
                busy, clash = set(), False
                for a, s in new:
                    for name in teacher_names(a.teacher):
                        for slot in range(s, s + int(a.duration)):
                            clash = clash or (name, slot) in busy and a not in block
                            busy.add((name, slot))
                if clash:
                    continue
                late = sum(min((s for a, s in new if g in _groups(a)), default=0) for g in _SHARED)
                for a, s in new:
                    a.start = hour_names[s]
                changed = sum((a.day, a.start) != (d, s) for a, d, s in original)
                score = (late, _split_subjects(day_items, hours), _teacher_gaps(activities, hours), not at_end, changed)
                candidates.append((score, len(candidates), {id(a): a.start for a in day_items}))
                for a, _d, s in original:
                    a.start = s

        baseline = conflict_keys(activities)
        gaps_before = group_gaps(activities)
        detached_before = len(detached_fol(activities, hour_names))
        for _score, _order, starts in sorted(candidates):
            for a in day_items:
                a.start = starts[id(a)]
            if (
                target not in mid_day_shared(activities, hour_names)
                and group_gaps(activities) <= gaps_before
                and len(detached_fol(activities, hour_names)) <= detached_before
                and not (conflict_keys(activities) - baseline)
            ):
                moved_count += 1
                break
            for a, _d, s in original:
                a.start = s
    return moved_count
