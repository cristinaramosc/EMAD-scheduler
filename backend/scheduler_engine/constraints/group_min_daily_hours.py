from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Set

try:
    from backend.scheduler_engine.constraints.base import Constraint
    from backend.scheduler_engine.constraints.group_conflict import _parent_and_quarter
    from backend.scheduler_engine.models import Conflict
    from backend.scheduler_engine.quarter_utils import group_names
    from backend.scheduler_engine.subject_utils import is_non_class_subject, is_non_lective_tutoria
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.constraints.base import Constraint
    from scheduler_engine.constraints.group_conflict import _parent_and_quarter
    from scheduler_engine.models import Conflict
    from scheduler_engine.quarter_utils import group_names
    from scheduler_engine.subject_utils import is_non_class_subject, is_non_lective_tutoria

CONFIG_KEY = "group_min_daily_hours_constraints"


def get_group_min_daily_hours(group_name: Optional[str], constraints: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """Mínim d'hores de classe d'un dia amb classe per al grup, o None."""
    if not group_name or not constraints:
        return None
    raw = constraints.get(str(group_name).strip().upper())
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _minutes(label: Any) -> Optional[int]:
    hour, sep, minute = str(label or "").strip().partition(":")
    if not sep:
        return None
    try:
        return int(hour) * 60 + int(minute)
    except ValueError:
        return None


class GroupMinDailyHoursConstraint(Constraint):
    """Un dia en què un grup té classe n'ha de tenir com a mínim X hores.

    Les hores es compten sobre la franja ocupada (1Q i 2Q a la mateixa hora
    compten una sola vegada). La tutoria no lectiva i coordinacions/reunions
    no compten com a classe.
    """

    def validate(self, schedule):
        constraints = (getattr(schedule, "configuration", None) or {}).get(CONFIG_KEY, {})
        conflicts: list[Conflict] = []
        if not constraints:
            return conflicts

        slots: Dict[tuple, Set[int]] = {}
        sample: Dict[tuple, Any] = {}
        for activity in schedule.all():
            if not activity.group or not activity.day:
                continue
            if is_non_lective_tutoria(activity.subject, activity.group) or is_non_class_subject(activity.subject):
                continue
            start = _minutes(activity.start)
            if start is None:
                continue
            parent_group, _ = _parent_and_quarter(activity.group, getattr(activity, "subject", None))
            for name in group_names(parent_group) or (parent_group,):
                key = (name, activity.day)
                slots.setdefault(key, set()).update(range(start // 30, start // 30 + int(activity.duration or 0)))
                sample.setdefault(key, activity)

        for (name, day), used in slots.items():
            activity = sample[(name, day)]
            minimum = get_group_min_daily_hours(name, constraints) or get_group_min_daily_hours(activity.group, constraints)
            if minimum is None or len(used) >= math.ceil(minimum * 2):
                continue
            conflicts.append(
                Conflict(
                    type="group_min_daily_hours",
                    message=(
                        f"El grup '{name}' només té {len(used) / 2:g} h de classe {day} "
                        f"(mínim {minimum:g} h)."
                    ),
                    day=day,
                    start=activity.start,
                    activities=[activity.id],
                    data={"group": name, "min_hours": minimum, "hours": len(used) / 2},
                )
            )
        return conflicts
