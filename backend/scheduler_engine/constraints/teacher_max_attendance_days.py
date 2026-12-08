from __future__ import annotations

from typing import Any, Dict, List, Optional

try:
    from backend.scheduler_engine.constraints.base import Constraint
    from backend.scheduler_engine.models import Conflict
    from backend.scheduler_engine.teacher_utils import teacher_names
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.constraints.base import Constraint
    from scheduler_engine.models import Conflict
    from scheduler_engine.teacher_utils import teacher_names


CONFIG_KEY = "teacher_max_attendance_days_constraints"


def get_teacher_max_attendance_days(
    teacher_name: Optional[str], constraints: Optional[Dict[str, Any]] = None
) -> Optional[int]:
    """Màxim de dies d'assistència al centre (qualsevol activitat), o None."""
    if not teacher_name or not constraints:
        return None

    raw_value = constraints.get(str(teacher_name).strip().casefold())
    if raw_value is None:
        return None

    try:
        value = int(raw_value)
    except (TypeError, ValueError):
        return None

    return value if value > 0 else None


class TeacherMaxAttendanceDaysConstraint(Constraint):
    """Un professor no pot ser al centre més dies dels configurats.

    A diferència de `TeacherMaxDaysConstraint` (només dies de classe), aquí
    compta qualsevol activitat: classe, tutoria, coordinació, reunions,
    claustre i hores de centre.
    """

    def validate(self, schedule):
        configuration = getattr(schedule, "configuration", None) or {}
        constraints = configuration.get(CONFIG_KEY, {})
        day_order = configuration.get("day_names", [])
        conflicts: list[Conflict] = []
        if not constraints:
            return conflicts

        activities_by_teacher: Dict[str, List[Any]] = {}
        for activity in schedule.all():
            if not activity.teacher or not activity.day:
                continue
            for teacher_name in teacher_names(activity.teacher):
                activities_by_teacher.setdefault(teacher_name.casefold(), []).append(activity)

        for teacher_name, activities in activities_by_teacher.items():
            max_days = get_teacher_max_attendance_days(teacher_name, constraints)
            if max_days is None:
                continue

            days_used = self._ordered_distinct_days(activities, day_order)
            if len(days_used) <= max_days:
                continue

            allowed_days = set(days_used[:max_days])
            for activity in activities:
                if activity.day in allowed_days:
                    continue
                conflicts.append(
                    Conflict(
                        type="teacher_max_attendance_days",
                        message=(
                            f"El professor '{activity.teacher}' ha de venir al centre "
                            f"més de {max_days} dies (assistència)."
                        ),
                        teacher=activity.teacher,
                        day=activity.day,
                        start=activity.start,
                        activities=[activity.id],
                        data={"teacher": activity.teacher, "max_attendance_days": max_days},
                    )
                )

        return conflicts

    @staticmethod
    def _ordered_distinct_days(activities: List[Any], day_order: List[str]) -> List[str]:
        distinct_days: List[str] = []
        for day in day_order:
            if day not in distinct_days and any(a.day == day for a in activities):
                distinct_days.append(day)
        for activity in activities:
            if activity.day not in distinct_days:
                distinct_days.append(activity.day)
        return distinct_days
