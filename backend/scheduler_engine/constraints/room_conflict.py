from __future__ import annotations

import re

try:
    from backend.scheduler_engine.constraints.base import Constraint
    from backend.scheduler_engine.models import Conflict
    from backend.scheduler_engine.quarter_utils import quarter_suffix
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.constraints.base import Constraint
    from scheduler_engine.models import Conflict
    from scheduler_engine.quarter_utils import quarter_suffix


class RoomConflictConstraint(Constraint):
    """Detecta si una aula està ocupada per més d'una activitat al mateix temps.

    Excepció: dues activitats poden compartir aula i franja si una és 1Q i
    l'altra 2Q (per assignatura o per grup), ja que mai coincideixen en el
    temps real (són trimestres/quadrimestres diferents del mateix curs).
    """

    def validate(self, schedule):
        conflicts = []
        occupied = {}

        for activity in schedule.all():
            if not activity.room or not activity.day or not activity.start:
                continue

            for slot in self._iter_slots(activity):
                key = (
                    activity.room,
                    activity.day,
                    slot,
                )
                bucket = occupied.setdefault(key, [])
                quarter = quarter_suffix(activity.subject) or quarter_suffix(activity.group)
                previous = next((
                    other for other in bucket
                    if quarter is None
                    or (quarter_suffix(other.subject) or quarter_suffix(other.group)) in (None, quarter)
                ), None)
                bucket.append(activity)

                if previous is None:
                    continue

                activities = [previous.id, activity.id]
                conflicts.append(
                    Conflict(
                        type="room_conflict",
                        message=(
                            f"L'aula '{activity.room}' ja està ocupada "
                            f"{activity.day} a les {activity.start}."
                        ),
                        room=activity.room,
                        day=activity.day,
                        start=activity.start,
                        activities=activities,
                        data={
                            "room": activity.room,
                            "day": activity.day,
                            "start": activity.start,
                            "activities": activities,
                        },
                    )
                )

        return conflicts

    def _iter_slots(self, activity):
        duration = max(int(getattr(activity, "duration", 1) or 1), 1)
        start_slot = self._parse_slot_index(activity.start)
        for offset in range(duration):
            yield start_slot + offset

    def _parse_slot_index(self, value):
        text_value = str(value or "")
        match = re.match(r"\s*(\d+):(\d+)", text_value)
        if match is None:
            digits = re.search(r"(\d+)", text_value)
            return int(digits.group(1)) * 2 if digits else 0
        hours = int(match.group(1))
        minutes = int(match.group(2))
        return (hours * 60 + minutes) // 30
