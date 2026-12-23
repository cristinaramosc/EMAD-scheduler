"""Activitats lligades a una altra: quan es mou una, les lligades es mouen amb ella.

- Parella 1Q/2Q: mateixa franja (desplaçament 0).
- "Consecutiva amb": enganxada just abans o després; es manté la mateixa distància.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Sequence, Tuple

try:
    from backend.scheduler_engine.quarter_utils import is_valid_quarter_pair, normalize_group_name, quarter_suffix
    from backend.scheduler_engine.teacher_utils import teacher_names
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.quarter_utils import is_valid_quarter_pair, normalize_group_name, quarter_suffix
    from scheduler_engine.teacher_utils import teacher_names


def _teachers(value: Any) -> set:
    return {name.casefold() for name in teacher_names(value)}


def _matches(activity: Any, assignment: Dict[str, Any]) -> bool:
    return (
        str(activity.subject or "").strip().casefold() == str(assignment.get("subject") or "").strip().casefold()
        and normalize_group_name(activity.group) == normalize_group_name(assignment.get("group"))
        and _teachers(activity.teacher) == _teachers(assignment.get("teacher"))
    )


def linked_partners(
    activities: Sequence[Any],
    target: Any,
    hour_names: Sequence[str],
    consecutive_pairs: Iterable[Tuple[Dict[str, Any], Dict[str, Any]]] = (),
) -> List[Tuple[Any, int]]:
    """Retorna [(activitat_lligada, desplaçament_en_franges)] respecte a l'inici
    de `target`. Si `target` es mou a la franja N, la lligada va a N + desplaçament."""
    hour_index = {name: position for position, name in enumerate(hour_names)}
    if target.start not in hour_index:
        return []
    target_start = hour_index[target.start]
    result: List[Tuple[Any, int]] = []
    seen = {target.id}

    quarter = quarter_suffix(target.subject)
    if quarter in {"1q", "2q"}:
        target_teachers = _teachers(target.teacher)
        for candidate in activities:
            if candidate.id in seen:
                continue
            candidate_quarter = quarter_suffix(candidate.subject)
            if candidate_quarter == quarter or candidate_quarter not in {"1q", "2q"}:
                continue
            if not is_valid_quarter_pair(target.group, target.subject, candidate.group, candidate.subject):
                continue
            candidate_teachers = _teachers(candidate.teacher)
            if target_teachers and candidate_teachers and target_teachers.isdisjoint(candidate_teachers):
                continue
            result.append((candidate, 0))
            seen.add(candidate.id)
            break

    for first, second in consecutive_pairs:
        for mine, other in ((first, second), (second, first)):
            if not _matches(target, mine):
                continue
            for candidate in activities:
                if candidate.id in seen or candidate.day != target.day or candidate.start not in hour_index:
                    continue
                if not _matches(candidate, other):
                    continue
                start = hour_index[candidate.start]
                touches = (
                    start == target_start + max(int(target.duration or 1), 1)
                    or start + max(int(candidate.duration or 1), 1) == target_start
                )
                if touches:
                    result.append((candidate, start - target_start))
                    seen.add(candidate.id)
                    break
    return result


def move_linked(
    partners: Sequence[Tuple[Any, int]], day: str, start: str, hour_names: Sequence[str]
) -> Dict[int, Tuple[str, str]]:
    """Mou les lligades amb el seu desplaçament. Retorna les posicions
    anteriors (id -> (dia, hora)) per poder desfer. Una lligada que quedaria
    fora de la graella no es mou."""
    hour_index = {name: position for position, name in enumerate(hour_names)}
    previous: Dict[int, Tuple[str, str]] = {}
    if start not in hour_index:
        return previous
    base = hour_index[start]
    for partner, offset in partners:
        position = base + offset
        if 0 <= position < len(hour_names):
            previous[partner.id] = (partner.day, partner.start)
            partner.day = day
            partner.start = hour_names[position]
    return previous


def swap_into(activities, target, old_day, old_start, blockers, hour_names, conflict_keys, baseline) -> bool:
    """Intercanvi: les classes que fan nosa van on era la que s'ha mogut,
    mantenint la posició relativa entre elles. No fa res si crea conflictes."""
    index = {name: position for position, name in enumerate(hour_names)}
    if not blockers or old_start not in index or any(b.start not in index for b in blockers):
        return False
    first = min(index[b.start] for b in blockers)
    saved = [(b, b.day, b.start) for b in blockers]
    for blocker, _day, start in saved:
        position = index[old_start] + index[start] - first
        if position + int(blocker.duration) > len(hour_names):
            break
        blocker.day, blocker.start = old_day, hour_names[position]
    else:
        if not (conflict_keys(activities) - baseline):
            return True
    for blocker, day, start in saved:
        blocker.day, blocker.start = day, start
    return False


def blocked_message(blockers) -> str:
    """Explica a l'usuari què impedeix el moviment."""
    if not blockers:
        return "Aquesta franja no és possible (disponibilitat o restriccions)."
    names = ", ".join(
        f"{b.subject} ({b.group or b.teacher})" + (" [fixa]" if getattr(b, "fixed", False) else "")
        for b in blockers
    )
    return f"No es pot recol·locar {names}: ni hi ha lloc el mateix dia ni es pot intercanviar."
