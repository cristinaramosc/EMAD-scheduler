"""Límit d'amplada del dia del professor (jornada completa: 9 h)."""

from backend.scheduler_engine.constraints.teacher_max_span import TeacherMaxSpanConstraint, get_teacher_max_span
from backend.scheduler_engine.models import Activity
from backend.scheduler_engine.models.schedule import Schedule

_HOURS = [f"{8 + i // 2}:{'00' if i % 2 == 0 else '30'}" for i in range(28)]


def _schedule(activities, constraints, hard=None, long_days=None):
    schedule = Schedule(activities)
    schedule.configuration = {"hour_names": _HOURS, "teacher_max_span_constraints": constraints}
    if long_days:
        schedule.configuration["teacher_max_long_days"] = long_days
    if hard:
        schedule.configuration["teacher_hard_span_slots"] = hard
    return schedule


def _act(id_, subject, start, duration, teacher="Bego", day="Dimarts"):
    return Activity(id=id_, teacher=teacher, subject=subject, group="GI", room="", day=day, start=start, duration=duration)


def test_get_teacher_max_span():
    assert get_teacher_max_span("Bego", {"bego": 18}) == 18
    assert get_teacher_max_span("Marc", {"bego": 18}) is None
    assert get_teacher_max_span("Bego", None) is None


def test_day_above_the_absolute_maximum_is_a_hard_conflict():
    # 8:00-9:00 i 20:00-21:30 = 13,5 h > 11 h
    acts = [_act(1, "A", "8:00", 2), _act(2, "B", "20:00", 3)]
    conflicts = TeacherMaxSpanConstraint().validate(_schedule(acts, {"bego": 18}, hard=22))
    assert "teacher_day_too_long" in [c.type for c in conflicts]


def test_only_one_day_per_week_may_exceed_the_usual_span():
    long_tuesday = [_act(1, "A", "10:30", 2), _act(2, "B", "19:30", 3)]  # 10,5 h
    long_thursday = [_act(3, "C", "10:30", 2, day="Dijous"), _act(4, "D", "19:30", 3, day="Dijous")]
    one = TeacherMaxSpanConstraint().validate(_schedule(long_tuesday, {"bego": 18}, hard=22))
    two = TeacherMaxSpanConstraint().validate(_schedule(long_tuesday + long_thursday, {"bego": 18}, hard=22))
    assert one == []
    assert [c.type for c in two] == ["teacher_max_span"]


def test_day_within_limit_and_other_teachers_are_fine():
    acts = [_act(1, "A", "12:30", 2), _act(2, "B", "20:00", 3)]  # 9 h exactes
    assert TeacherMaxSpanConstraint().validate(_schedule(acts, {"bego": 18})) == []
    wide = [_act(1, "A", "8:00", 2, teacher="Marc"), _act(2, "B", "20:00", 3, teacher="Marc")]
    assert TeacherMaxSpanConstraint().validate(_schedule(wide, {"bego": 18})) == []


def test_group_breaks_do_not_widen_the_day():
    acts = [_act(1, "A", "12:30", 2), _act(2, "Descans", "8:00", 1)]
    assert TeacherMaxSpanConstraint().validate(_schedule(acts, {"bego": 18})) == []


def test_configured_number_of_long_days_is_allowed():
    long_tuesday = [_act(1, "A", "10:30", 2), _act(2, "B", "19:30", 3)]
    long_thursday = [_act(3, "C", "10:30", 2, day="Dijous"), _act(4, "D", "19:30", 3, day="Dijous")]
    long_friday = [_act(5, "E", "10:30", 2, day="Divendres"), _act(6, "F", "19:30", 3, day="Divendres")]
    two_ok = TeacherMaxSpanConstraint().validate(_schedule(long_tuesday + long_thursday, {"bego": 18}, hard=24, long_days=2))
    three = TeacherMaxSpanConstraint().validate(
        _schedule(long_tuesday + long_thursday + long_friday, {"bego": 18}, hard=24, long_days=2)
    )
    assert two_ok == []
    assert [c.type for c in three] == ["teacher_max_span"]
