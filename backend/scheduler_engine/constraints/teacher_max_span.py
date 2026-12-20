from __future__ import annotations

from typing import Any, Dict, Optional

try:
    from backend.scheduler_engine.constraints.base import Constraint
    from backend.scheduler_engine.models import Conflict
    from backend.scheduler_engine.teacher_utils import teacher_names
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.constraints.base import Constraint
    from scheduler_engine.models import Conflict
    from scheduler_engine.teacher_utils import teacher_names


def get_teacher_max_span(
    teacher_name: Optional[str], constraints: Optional[Dict[str, Any]] = None
) -> Optional[int]:
    """Amplada màxima del dia del professor, en franges de 30 min (primera a
    última activitat, dinar inclòs). `None` si no té límit."""
    if not teacher_name or not constraints:
        return None
    raw_value = constraints.get(str(teacher_name).strip().casefold())
    try:
        value = int(raw_value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


class TeacherMaxSpanConstraint(Constraint):
    """L'amplada del dia d'un professor (de la primera a l'última activitat)
    no pot superar el màxim configurat. Els descansos de grup no compten."""

    def validate(self, schedule):
        configuration = getattr(schedule, "configuration", {}) or {}
        constraints = configuration.get("teacher_max_span_constraints") or {}
        hour_names = [str(name or "").strip() for name in configuration.get("hour_names", [])]
        conflicts: list[Conflict] = []
        if (not constraints and not configuration.get("teacher_hard_span_slots")) or not hour_names:
            return conflicts
        hour_index = {name: position for position, name in enumerate(hour_names)}

        per_day: Dict[tuple, list] = {}
        for activity in schedule.all():
            if not activity.teacher or not activity.day or activity.start not in hour_index:
                continue
            if str(activity.subject or "").strip().casefold() == "descans":
                continue
            for teacher_name in teacher_names(activity.teacher):
                per_day.setdefault((teacher_name.casefold(), activity.day), []).append(activity)

        hard_slots = configuration.get("teacher_hard_span_slots")
        spans: Dict[str, list] = {}
        for (teacher_name, day), activities in per_day.items():
            first = min(hour_index[a.start] for a in activities)
            last = max(hour_index[a.start] + max(int(a.duration or 1), 1) for a in activities)
            latest = max(activities, key=lambda a: hour_index[a.start])
            spans.setdefault(teacher_name, []).append((last - first, day, latest))

        for teacher_name, days in spans.items():
            max_span = get_teacher_max_span(teacher_name, constraints)
            long_days = []
            for span, day, latest in days:
                if hard_slots and span > int(hard_slots):
                    conflicts.append(
                        Conflict(
                            type="teacher_day_too_long",
                            message=(
                                f"El professor '{latest.teacher}' té un dia de {span / 2:g} h ({day}): "
                                f"el màxim absolut és {int(hard_slots) / 2:g} h."
                            ),
                            teacher=latest.teacher,
                            day=day,
                            start=latest.start,
                            activities=[latest.id],
                            data={"teacher": latest.teacher, "hard_span_slots": int(hard_slots)},
                        )
                    )
                if max_span is not None and span > max_span:
                    long_days.append((span, day, latest))
            # Només els dies permesos per setmana poden passar de l'amplada habitual: els altres
            # (sempre queda el més llarg) són conflicte.
            allowed_long = int(configuration.get("teacher_max_long_days") or 1)
            for span, day, latest in sorted(long_days, key=lambda item: -item[0])[allowed_long:]:
                conflicts.append(
                    Conflict(
                        type="teacher_max_span",
                        message=(
                            f"El professor '{latest.teacher}' té un dia de {span / 2:g} h ({day}), "
                            f"per sobre de {max_span / 2:g} h: només un dia a la setmana ho pot superar."
                        ),
                        teacher=latest.teacher,
                        day=day,
                        start=latest.start,
                        activities=[latest.id],
                        data={"teacher": latest.teacher, "max_span_slots": max_span},
                    )
                )
        return conflicts
