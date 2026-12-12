"""Una assignatura no es pot repetir el mateix dia al mateix grup.

Fins ara aquesta regla només la feia complir el col·locador voraç
(`GreedyPlacementStrategy._group_same_subject_day_conflict_exists`). El motor
de validació i el solver (OR-Tools) no la coneixien, així que qualsevol pas
posterior (moviments manuals, compactació, reparació amb solver, acceptar una
proposta...) podia deixar la mateixa assignatura dues vegades el mateix dia
(per exemple a 2n COM) sense cap avís.

Excepcions (les mateixes que ja té el col·locador):
- GPP, que es pot repetir el mateix dia en qualsevol cas;
- parelles 1Q/2Q vàlides;
- descansos de grup entre dues sessions;
- parelles declarades a la columna "Consecutiva amb";
- grups desdoblats amb professor diferent;
- dues classes amb "Horari fix" (decisió explícita de l'usuari);
- sessions de la mateixa assignatura/grup/professor quan l'assignació declara
  "Durades de sessió permeses" amb 2 o més sessions (p.ex. 2+1).
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

try:
    from backend.scheduler_engine.constraints.base import Constraint
    from backend.scheduler_engine.models import Conflict
    from backend.scheduler_engine.quarter_utils import (
        group_names,
        is_valid_quarter_pair,
        normalize_group_name,
        parent_and_quarter,
    )
    from backend.scheduler_engine.subject_utils import is_non_class_subject, is_non_lective_tutoria
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.constraints.base import Constraint
    from scheduler_engine.models import Conflict
    from scheduler_engine.quarter_utils import (
        group_names,
        is_valid_quarter_pair,
        normalize_group_name,
        parent_and_quarter,
    )
    from scheduler_engine.subject_utils import is_non_class_subject, is_non_lective_tutoria


def _key(subject: Any, group: Any, teacher: Any) -> Tuple[str, str, str]:
    return (
        str(subject or "").strip().casefold(),
        str(group or "").strip().casefold(),
        str(teacher or "").strip().casefold(),
    )


def is_unconditionally_repeatable_subject(subject: Any) -> bool:
    """GPP es pot repetir el mateix dia independentment de la resta de condicions."""
    return normalize_group_name(str(subject or "")) == "gpp"


def declared_pair_keys(configuration: Optional[Dict[str, Any]]) -> Set[frozenset]:
    """Parelles (assignatura, grup, professor) declarades a "Consecutiva amb"."""
    pairs: Set[frozenset] = set()
    for pair in (configuration or {}).get("consecutive_pairs") or []:
        first, second = _key(*pair["a"]), _key(*pair["b"])
        if first != second:
            pairs.add(frozenset({first, second}))
    return pairs


def is_declared_pair(pairs: Set[frozenset], first: Tuple[str, str, str], second: Tuple[str, str, str]) -> bool:
    return bool(pairs) and frozenset({first, second}) in pairs


def split_allowed_keys(configuration: Optional[Dict[str, Any]]) -> Set[Tuple[str, str, str]]:
    """Assignacions (assignatura, grup, professor) amb \"Durades de sessió permeses\"
    de 2 o més sessions (p.ex. 2+1): l'usuari ha decidit explícitament que es
    poden partir, així que les seves sessions poden caure el mateix dia."""
    return {_key(*item) for item in (configuration or {}).get("same_day_split") or []}


def is_split_allowed(keys: Set[Tuple[str, str, str]], first: Tuple[str, str, str], second: Tuple[str, str, str]) -> bool:
    return bool(keys) and first == second and first in keys


def is_support_pair(
    pairs: Optional[Iterable[Dict[str, Any]]],
    first: Tuple[str, str, str],
    second: Tuple[str, str, str],
) -> bool:
    for pair in pairs or ():
        main = pair.get("main") or ()
        support = pair.get("support") or ()
        if len(main) != 3 or len(support) != 3:
            continue
        main_key = _key(*main)
        support_key = _key(*support)
        if frozenset({main_key, support_key}) == frozenset({first, second}):
            return True
    return False


def group_break_between(
    configuration: Optional[Dict[str, Any]],
    group: Optional[str],
    day: Optional[str],
    first_start: Optional[str],
    second_start: Optional[str],
) -> bool:
    """Indica si hi ha un descans guardat del grup entre dues franges."""
    configuration = configuration or {}
    group_key = str(group or "").strip().casefold()
    day_key = str(day or "").strip().casefold()
    if not group_key or not day_key or not first_start or not second_start:
        return False

    def minutes(value: Any) -> Optional[int]:
        text = str(value or "").strip()
        if ":" not in text:
            return None
        hour, _, minute = text.partition(":")
        try:
            return int(hour) * 60 + int(minute)
        except ValueError:
            return None

    first = minutes(first_start)
    second = minutes(second_start)
    if first is None or second is None:
        return False
    low, high = sorted((first, second))

    raw_breaks = configuration.get("break_slots") or {}
    if isinstance(raw_breaks, dict):
        for name, slots in raw_breaks.items():
            if str(name).strip().casefold() != group_key:
                continue
            for slot in slots or ():
                slot_text = str(slot).strip()
                if " " not in slot_text:
                    continue
                slot_day, slot_start = slot_text.rsplit(" ", 1)
                break_minute = minutes(slot_start)
                if slot_day.strip().casefold() == day_key and break_minute is not None:
                    if low < break_minute < high:
                        return True

    day_names = [str(name).strip().casefold() for name in (configuration.get("day_names") or ())]
    hour_names = [str(name).strip().casefold() for name in (configuration.get("hour_names") or ())]
    indexed_breaks = configuration.get("group_break_slots") or {}
    for name, slots in indexed_breaks.items():
        if str(name).strip().casefold() != group_key:
            continue
        try:
            day_index = day_names.index(day_key)
        except ValueError:
            continue
        for slot_day, slot_hour in slots:
            if slot_day != day_index or slot_hour >= len(hour_names):
                continue
            break_minute = minutes(hour_names[slot_hour])
            if break_minute is not None and low < break_minute < high:
                return True
    return False


def individual_groups(group: Optional[str], subject: Optional[str]) -> Tuple[str, ...]:
    parent, _ = parent_and_quarter(group, subject)
    return group_names(parent) or ((parent,) if parent else ())


class GroupSameSubjectDayConstraint(Constraint):
    """Cap grup pot repetir una assignatura el mateix dia, excepte les permeses."""

    def validate(self, schedule) -> List[Conflict]:
        configuration = getattr(schedule, "configuration", None) or {}
        pairs = declared_pair_keys(configuration)
        split_groups = {normalize_group_name(name) for name in configuration.get("split_groups") or ()}
        split_keys = split_allowed_keys(configuration)
        support_pairs = configuration.get("support_pairs") or ()

        buckets: Dict[Tuple[str, str, str], List[Any]] = {}
        for activity in schedule.all():
            if not (activity.group and activity.day and activity.start and activity.subject):
                continue
            if is_non_class_subject(activity.subject) or is_non_lective_tutoria(activity.subject, activity.group):
                continue
            subject_key = normalize_group_name(activity.subject)
            for name in individual_groups(activity.group, activity.subject):
                buckets.setdefault((name, activity.day, subject_key), []).append(activity)

        conflicts: List[Conflict] = []
        reported: Set[Tuple[int, int]] = set()
        for (name, day, _subject), items in buckets.items():
            if len(items) < 2:
                continue
            items = sorted(items, key=lambda item: (self._minutes(item.start), item.id))
            first = items[0]
            label = next((item.group for item in items if str(item.group).strip().casefold() == name), name)
            for other in items[1:]:
                if self._exempt(first, other, pairs, split_groups, name, split_keys, configuration, support_pairs):
                    continue
                pair_id = (min(first.id, other.id), max(first.id, other.id))
                if pair_id in reported:
                    continue
                reported.add(pair_id)
                conflicts.append(
                    Conflict(
                        type="group_same_subject_day",
                        message=(
                            f"El grup '{label}' ja té l'assignatura '{other.subject}' el {day} "
                            f"(a les {first.start} i a les {other.start}): una assignatura no es pot "
                            "repetir el mateix dia."
                        ),
                        day=day,
                        start=other.start,
                        activities=[first.id, other.id],
                        data={"group": name, "subject": other.subject},
                    )
                )
        return conflicts

    @staticmethod
    def _exempt(
        first,
        other,
        pairs: Set[frozenset],
        split_groups: Set[str],
        group_name: str,
        split_keys=frozenset(),
        configuration=None,
        support_pairs=(),
    ) -> bool:
        if is_unconditionally_repeatable_subject(first.subject):
            return True
        if is_valid_quarter_pair(first.group, first.subject, other.group, other.subject):
            return True
        if is_declared_pair(
            pairs,
            _key(first.subject, first.group, first.teacher),
            _key(other.subject, other.group, other.teacher),
        ):
            return True
        if is_split_allowed(
            split_keys,
            _key(first.subject, first.group, first.teacher),
            _key(other.subject, other.group, other.teacher),
        ):
            return True
        if getattr(first, "fixed", False) and getattr(other, "fixed", False):
            return True
        if is_support_pair(
            support_pairs,
            _key(first.subject, first.group, first.teacher),
            _key(other.subject, other.group, other.teacher),
        ):
            return True
        first_teacher = str(first.teacher or "").strip().casefold()
        other_teacher = str(other.teacher or "").strip().casefold()
        if first_teacher and other_teacher and first_teacher != other_teacher:
            return True
        if group_break_between(
            configuration,
            group_name,
            getattr(first, "day", None),
            getattr(first, "start", None),
            getattr(other, "start", None),
        ):
            return True
        return False

    @staticmethod
    def _minutes(value: Any) -> int:
        text = str(value or "")
        hours, _, minutes = text.partition(":")
        try:
            return int(hours) * 60 + int(minutes or 0)
        except ValueError:
            return 0
