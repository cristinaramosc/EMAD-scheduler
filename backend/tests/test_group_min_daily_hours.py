from backend.scheduler_engine.constraints.group_min_daily_hours import GroupMinDailyHoursConstraint
from backend.scheduler_engine.models import Activity, Schedule


def _schedule(lessons, minimum=3):
    schedule = Schedule(lessons=lessons)
    schedule.configuration = {"group_min_daily_hours_constraints": {"2N APGI": minimum}}
    return schedule


def test_a_day_with_less_than_the_minimum_hours_is_reported():
    schedule = _schedule([
        Activity(1, "Bego", "Multimèdia", "2n APGI", "", "Dilluns", "8:30", 2),   # 1 h
        Activity(2, "Bet", "Dx artístic", "2n APGI", "", "Dilluns", "9:30", 2),   # 1 h
        Activity(3, "Bego", "Multimèdia", "2n APGI", "", "Dimarts", "10:30", 6),  # 3 h
    ])

    conflicts = GroupMinDailyHoursConstraint().validate(schedule)

    assert [(c.type, c.day) for c in conflicts] == [("group_min_daily_hours", "Dilluns")]
    assert conflicts[0].data["hours"] == 2.0


def test_exactly_the_minimum_is_fine_and_quarter_overlaps_count_once():
    schedule = _schedule([
        Activity(1, "Sònia", "Foto 1Q", "2n APGI", "", "Dimecres", "12:00", 4),
        Activity(2, "Úrsula", "Anglès 2Q", "2n APGI", "", "Dimecres", "12:00", 4),  # mateixa franja
    ], minimum=2)

    assert GroupMinDailyHoursConstraint().validate(schedule) == []


def test_non_class_activities_and_groups_without_minimum_are_ignored():
    schedule = _schedule([
        Activity(1, "Alfred", "Coordinació ED", "2n APGI", "", "Dijous", "9:00", 2),
        Activity(2, "Inno", "FOL", "1r APGI", "", "Dijous", "9:00", 2),  # sense mínim configurat
    ])

    assert GroupMinDailyHoursConstraint().validate(schedule) == []
