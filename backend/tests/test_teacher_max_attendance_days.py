from backend.scheduler_engine.constraints.teacher_max_attendance_days import (
    TeacherMaxAttendanceDaysConstraint,
    get_teacher_max_attendance_days,
)
from backend.scheduler_engine.engine import SchedulerEngine
from backend.scheduler_engine.models import Activity, Schedule


def _schedule(lessons, limit):
    schedule = Schedule(lessons=lessons)
    schedule.configuration = {
        "day_names": ["dilluns", "dimarts", "dimecres", "dijous", "divendres"],
        "teacher_max_attendance_days_constraints": {"nuria": limit},
    }
    return schedule


def test_attendance_counts_non_class_activities():
    # 2 dies de classe + coordinació en un tercer + reunió en un quart = 4 dies.
    schedule = _schedule(
        [
            Activity(1, "Nuria", "Dibuix", "GP", "", "dilluns", "08:00", 1),
            Activity(2, "Nuria", "Pintura", "GP", "", "dimarts", "08:00", 1),
            Activity(3, "Nuria", "Coordinació ED", "", "", "dimecres", "09:00", 1),
            Activity(4, "Nuria", "Reunió", "", "", "dijous", "09:00", 1),
        ],
        3,
    )

    conflicts = TeacherMaxAttendanceDaysConstraint().validate(schedule)

    assert [c.type for c in conflicts] == ["teacher_max_attendance_days"]
    assert conflicts[0].day == "dijous"
    assert conflicts[0].activities == [4]


def test_attendance_within_limit_has_no_conflicts():
    schedule = _schedule(
        [
            Activity(1, "Nuria", "Dibuix", "GP", "", "dilluns", "08:00", 1),
            Activity(2, "Nuria", "Coordinació ED", "", "", "dilluns", "10:00", 1),
            Activity(3, "Nuria", "Pintura", "GP", "", "dimarts", "08:00", 1),
            Activity(4, "Nuria", "Reunió", "", "", "dimecres", "14:00", 1),
        ],
        3,
    )

    assert TeacherMaxAttendanceDaysConstraint().validate(schedule) == []


def test_class_days_limit_is_independent_of_attendance_limit():
    # Només límit lectiu (2): la coordinació en un tercer dia NO l'infringeix.
    schedule = Schedule(
        lessons=[
            Activity(1, "Nuria", "Dibuix", "GP", "", "dilluns", "08:00", 1),
            Activity(2, "Nuria", "Pintura", "GP", "", "dimarts", "08:00", 1),
            Activity(3, "Nuria", "Coordinació ED", "", "", "dimecres", "09:00", 1),
        ]
    )
    schedule.configuration = {
        "day_names": ["dilluns", "dimarts", "dimecres"],
        "teacher_max_days_constraints": {"nuria": 2},
    }

    types = {c.type for c in SchedulerEngine().validate(schedule)}

    assert "teacher_max_days" not in types
    assert "teacher_max_attendance_days" not in types


def test_get_limit_ignores_empty_or_invalid_values():
    assert get_teacher_max_attendance_days("Nuria", {"nuria": 3}) == 3
    assert get_teacher_max_attendance_days("Nuria", {"nuria": 0}) is None
    assert get_teacher_max_attendance_days("Nuria", {"nuria": "x"}) is None
    assert get_teacher_max_attendance_days("Eli", {"nuria": 3}) is None
    assert get_teacher_max_attendance_days("Nuria", None) is None
