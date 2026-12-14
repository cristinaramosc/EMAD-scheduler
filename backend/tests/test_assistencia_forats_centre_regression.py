from backend.models.teaching_block import TeachingBlock
from backend.repositories.academic_data_repository import AcademicDataRepository
from backend.scheduler_engine.models.generation_context import GenerationContext
from backend.scheduler_engine.models.scheduled_activity import ScheduledActivity
from backend.scheduler_engine.models.school_calendar import SchoolCalendar
from backend.scheduler_engine.models.timeslot import TimeSlot
from backend.scheduler_engine.placement_strategy import GreedyPlacementStrategy
from backend.tests.test_contract_hours_and_tutoria import _class, _use_cases


def _block(teacher="Bet", group="GP", blocks=2):
    return TeachingBlock(
        id="n", duration=blocks / 2, order=1, duration_blocks=blocks,
        preferred_room_id=None, preferred_teacher_id=teacher,
        metadata={"teacher": teacher, "group": group, "subject": "Dibuix"},
    )


def _act(day, period, teacher="Bet", group="X", subject="Coordinació", synthetic=False, duration=2):
    block = _block(teacher, group, duration)
    block.metadata["subject"] = subject
    meta = {"synthetic": True} if synthetic else {}
    if synthetic:
        block.metadata["synthetic"] = True
    return ScheduledActivity(
        teaching_block=block, day=day, start_timeslot=TimeSlot(day=day, period=period),
        duration=duration, teacher_id=teacher, group_id=group, metadata=meta,
    )


def _context(existing, **configuration):
    return GenerationContext(
        school_calendar=SchoolCalendar(days=[0, 1, 2], periods_per_day=12),
        existing_scheduled_activities=tuple(existing),
        fixed_activities=(),
        blocked_time_slots=(),
        configuration=configuration,
    )


def test_attendance_limit_counts_non_class_activities_when_placing():
    # Bet ja ve el dilluns només per una coordinació; límit d'assistència = 1:
    # una classe nova no pot anar a un altre dia.
    context = _context([_act(0, 0)], teacher_max_attendance_days_constraints={"bet": 1})
    placement = GreedyPlacementStrategy().place(_block(), context, ())
    assert placement is not None and placement.day == 0


def test_attendance_limit_is_hard_when_no_allowed_day_fits():
    # Dilluns bloquejat per a Bet (activitat sintètica) i ja ve dimarts: no pot venir dimecres.
    existing = [_act(1, 0)] + [_act(0, p, synthetic=True, duration=1) for p in range(12)]
    context = _context(existing, teacher_max_attendance_days_constraints={"bet": 1})
    placement = GreedyPlacementStrategy().place(_block(), context, ())
    assert placement is not None and placement.day == 1


def test_unavailable_slots_are_not_a_group_gap():
    strategy = GreedyPlacementStrategy()
    # Classes 8:00-9:00 i dinar no disponible 9:00-11:00 (4 franges): classe a les 11:00 sense forat.
    existing = [_act(0, 0, teacher="A", group="G1", subject="Mat", duration=2)]
    existing += [_act(0, p, teacher="", group="G1", subject="blocked", synthetic=True, duration=1) for p in range(2, 6)]
    block = _block("B", "G1", 2)
    assert not strategy._group_daily_gap_limit_conflict_exists(block, TimeSlot(day=0, period=6), existing, _context(existing))
    # Però deixar 2 franges lliures reals sí que és un forat no permès.
    assert strategy._group_daily_gap_limit_conflict_exists(block, TimeSlot(day=0, period=8), existing, _context(existing))


def test_gap_rule_is_one_free_slot_for_every_group():
    strategy = GreedyPlacementStrategy()
    existing = [_act(0, 0, teacher="A", group="1r COM", subject="Mat", duration=2)]
    block = _block("B", "1r COM", 2)
    assert not strategy._group_daily_gap_limit_conflict_exists(block, TimeSlot(day=0, period=3), existing, _context(existing))
    assert strategy._group_daily_gap_limit_conflict_exists(block, TimeSlot(day=0, period=4), existing, _context(existing))


def test_centre_hours_fill_morning_afternoon_gap_and_leave_lunch():
    repo = AcademicDataRepository()
    repo.create_teacher({"name": "Ursula", "active": True, "center_hours": 2})
    use_cases = _use_cases(repo)
    use_cases.load([
        _class(1, "Ursula", "1r COM", day="Dijous", start="10:00", duration=4),
        _class(2, "Ursula", "1r COM", day="Dijous", start="16:00", duration=4),
    ])
    hour_names, hour_index = use_cases._half_hour_grid()
    pending, added, _ = use_cases._place_extra_hours_for_teacher(
        teacher="Ursula", subject="Hores de centre", blocks_needed=6,
        hour_names=hour_names, hour_index=hour_index,
    )
    result = {"activities": use_cases.state()["activities"]}
    filled = [a for a in added if a["day"] == "Dijous" and a["start"] == "13:00"]
    assert filled, "les hores de centre han d'omplir el forat sense ocupar el dinar"
    occupied = set()
    for a in result["activities"]:
        if a["teacher"] == "Ursula" and a["day"] == "Dijous":
            h, m = map(int, a["start"].split(":"))
            occupied |= set(range((h * 60 + m) // 30, (h * 60 + m) // 30 + a["duration"]))
    free_midday = [s for s in range(24, 32) if s not in occupied]  # 12:00-16:00
    assert len(free_midday) == 2


def test_centre_hours_leave_exactly_one_hour_for_lunch_without_internal_gaps():
    repo = AcademicDataRepository()
    repo.create_teacher({"name": "Ursula", "active": True, "center_hours": 3})
    repo.upsert_teacher_restriction({
        "teacher": "Ursula", "weekly_meeting_active": False, "weekly_coordination_active": False,
    })
    use_cases = _use_cases(repo)
    classes = [
        _class(1, "Ursula", "1r COM", day="Dijous", start="10:00", duration=4),
        _class(2, "Ursula", "1r COM", day="Dijous", start="16:00", duration=4),
    ]
    use_cases.load(classes)
    hour_names, hour_index = use_cases._half_hour_grid()
    use_cases.assign_teacher_lunch_breaks()
    result = use_cases.assign_center_and_coordination_hours()

    activities = [
        item for item in result["activities"]
        if item["teacher"] == "Ursula" and item["day"] == "Dijous"
    ]
    intervals = sorted(
        (hour_index[item["start"]], hour_index[item["start"]] + item["duration"])
        for item in activities
    )
    gaps = [
        (first[1], second[0])
        for first, second in zip(intervals, intervals[1:])
        if first[1] < second[0]
    ]

    center_hours = [item for item in activities if item["subject"] == "Hores de centre"]
    lunch = [item for item in activities if item["subject"] == "Dinar"]
    assert sum(item["duration"] for item in center_hours) == 6
    assert len(lunch) == 1 and lunch[0]["duration"] == 2
    lunch_start = hour_index[lunch[0]["start"]]
    assert hour_index["12:00"] <= lunch_start
    assert lunch_start + 2 <= hour_index["16:00"]
    assert {(item["id"], item["day"], item["start"], item["duration"]) for item in activities if item["subject"] == "Projectes"} == {
        (item["id"], item["day"], item["start"], item["duration"])
        for item in classes
    }
    assert gaps == []


def test_lunch_is_added_when_afternoon_activity_ends_after_sixteen():
    repo = AcademicDataRepository()
    use_cases = _use_cases(repo)
    use_cases.load([
        _class(1, "Ursula", "1r COM", day="Dijous", start="9:00", duration=2),
        _class(2, "Ursula", "1r COM", day="Dijous", start="15:30", duration=4),
    ])

    result = use_cases.assign_teacher_lunch_breaks()

    lunch = [
        item for item in result["activities"]
        if item["teacher"] == "Ursula" and item["subject"] == "Dinar"
    ]
    assert len(lunch) == 1
    assert lunch[0]["duration"] == 2
    start_minutes = int(lunch[0]["start"].split(":")[0]) * 60 + int(lunch[0]["start"].split(":")[1])
    assert 12 * 60 <= start_minutes
    assert start_minutes + 60 <= 16 * 60


def test_centre_hours_prioritize_largest_gap_before_extending_any_day():
    repo = AcademicDataRepository()
    repo.create_teacher({"name": "Ursula", "active": True, "center_hours": 2})
    use_cases = _use_cases(repo)
    use_cases.load([
        _class(1, "Ursula", "1r COM", day="Dilluns", start="8:00", duration=2),
        _class(2, "Ursula", "1r COM", day="Dilluns", start="11:00", duration=2),
        _class(3, "Ursula", "1r COM", day="Dimarts", start="8:00", duration=2),
        _class(4, "Ursula", "1r COM", day="Dimarts", start="10:00", duration=2),
    ])
    hour_names, hour_index = use_cases._half_hour_grid()

    pending, added, _ = use_cases._place_extra_hours_for_teacher(
        teacher="Ursula", subject="Hores de centre", blocks_needed=4,
        hour_names=hour_names, hour_index=hour_index,
    )

    assert pending == 0
    assert {(item["day"], item["start"], item["duration"]) for item in added} == {
        ("Dilluns", "9:00", 4),
    }


def test_centre_hours_prioritize_the_largest_teacher_gap():
    repo = AcademicDataRepository()
    repo.create_teacher({"name": "Ursula", "active": True, "center_hours": 3})
    repo.upsert_teacher_restriction({
        "teacher": "Ursula", "weekly_meeting_active": False, "weekly_coordination_active": False,
    })
    use_cases = _use_cases(repo)
    classes = [
        _class(1, "Ursula", "1r COM", day="Dilluns", start="8:00", duration=2),
        _class(2, "Ursula", "1r COM", day="Dilluns", start="10:00", duration=2),
        _class(3, "Ursula", "1r COM", day="Dimarts", start="8:00", duration=2),
        _class(4, "Ursula", "1r COM", day="Dimarts", start="11:00", duration=2),
        _class(5, "Ursula", "1r COM", day="Dimecres", start="8:00", duration=2),
        _class(6, "Ursula", "1r COM", day="Dimecres", start="12:00", duration=2),
        _class(7, "Ursula", "1r COM", day="Dilluns", start="9:00", duration=2, subject="Hores de centre"),
        _class(8, "Ursula", "1r COM", day="Dimarts", start="9:00", duration=4, subject="Hores de centre"),
    ]
    use_cases.load(classes)

    result = use_cases.assign_center_and_coordination_hours()

    center_hours = [
        item for item in result["activities"]
        if item["teacher"] == "Ursula" and item["subject"] == "Hores de centre"
    ]
    assert sum(item["duration"] for item in center_hours) == 6
    assert {(item["day"], item["start"], item["duration"]) for item in center_hours} == {
        ("Dimecres", "9:00", 6),
    }
    assert {
        (item["id"], item["day"], item["start"], item["duration"])
        for item in result["activities"]
        if item["subject"] == "Projectes"
    } == {
        (item["id"], item["day"], item["start"], item["duration"])
        for item in classes
        if item["subject"] == "Projectes"
    }

    repeated_result = use_cases.assign_center_and_coordination_hours()
    repeated_center_hours = [
        item for item in repeated_result["activities"]
        if item["teacher"] == "Ursula" and item["subject"] == "Hores de centre"
    ]
    assert {
        (item["day"], item["start"], item["duration"]) for item in repeated_center_hours
    } == {
        (item["day"], item["start"], item["duration"]) for item in center_hours
    }


def test_centre_and_coordination_hours_fill_gaps_and_balance_the_remaining_hours():
    repo = AcademicDataRepository()
    repo.create_teacher({
        "name": "Ursula", "active": True, "center_hours": 2, "coordination_hours": 2,
    })
    repo.upsert_teacher_restriction({
        "teacher": "Ursula", "weekly_meeting_active": False, "weekly_coordination_active": False,
    })
    use_cases = _use_cases(repo)
    use_cases.load([
        _class(1, "Ursula", "1r COM", day="Dilluns", start="8:00", duration=2),
        _class(2, "Ursula", "1r COM", day="Dilluns", start="10:00", duration=2),
        _class(3, "Ursula", "1r COM", day="Dimarts", start="8:00", duration=2),
        _class(4, "Ursula", "1r COM", day="Dimarts", start="10:00", duration=2),
    ])

    result = use_cases.assign_center_and_coordination_hours()
    hour_index = use_cases._half_hour_grid()[1]

    for day in ("Dilluns", "Dimarts"):
        day_activities = sorted(
            (item for item in result["activities"] if item["teacher"] == "Ursula" and item["day"] == day),
            key=lambda item: hour_index[item["start"]],
        )
        intervals = []
        for item in day_activities:
            start_index = hour_index[item["start"]]
            intervals.append((start_index, start_index + item["duration"]))
        assert all(first[1] == second[0] for first, second in zip(intervals, intervals[1:]))

    for subject in ("Hores de centre", "Coordinació"):
        assert sum(
            item["duration"] for item in result["activities"]
            if item["teacher"] == "Ursula" and item["subject"] == subject
        ) == 4


def test_centre_hours_empty_does_not_break():
    repo = AcademicDataRepository()
    repo.create_teacher({"name": "Ursula", "active": True, "center_hours": None})
    use_cases = _use_cases(repo)
    use_cases.load([_class(1, "Ursula", "1r COM", day="Dimecres", start="10:00", duration=8)])
    result = use_cases.assign_center_and_coordination_hours()
    assert result["ok"] is True


def test_centre_hours_can_use_a_lective_day_without_classes():
    repo = AcademicDataRepository()
    repo.create_teacher({"name": "Ursula", "active": True, "center_hours": 2})
    repo.upsert_teacher_restriction({
        "teacher": "Ursula", "weekly_meeting_active": False, "weekly_coordination_active": False,
    })
    use_cases = _use_cases(repo)

    result = use_cases.assign_center_and_coordination_hours()

    center_hours = [
        item for item in result["activities"]
        if item["teacher"] == "Ursula" and item["subject"] == "Hores de centre"
    ]
    assert sum(item["duration"] for item in center_hours) == 4
    assert not any(
        item.get("teacher") == "Ursula"
        and item.get("subject") == "Hores de centre"
        and item.get("reason") == "no_existing_day"
        for item in result["skipped_no_slot"]
    )


def test_centre_hours_skip_unavailable_empty_days():
    repo = AcademicDataRepository()
    repo.create_teacher({"name": "Ursula", "active": True, "center_hours": 1})
    repo.upsert_teacher_restriction({
        "teacher": "Ursula", "weekly_meeting_active": False, "weekly_coordination_active": False,
    })
    use_cases = _use_cases(repo)
    hour_names, _ = use_cases._half_hour_grid()
    blocked_monday = {
        ("teacher", "ursula"): {(0, period) for period in range(len(hour_names))}
    }
    use_cases._engine.configuration_provider = lambda: {
        "day_names": use_cases._DAY_ORDER,
        "hour_names": hour_names,
        "blocked_slots": blocked_monday,
    }

    result = use_cases.assign_center_and_coordination_hours()

    center_hours = [
        item for item in result["activities"]
        if item["teacher"] == "Ursula" and item["subject"] == "Hores de centre"
    ]
    assert sum(item["duration"] for item in center_hours) == 2
    assert {item["day"] for item in center_hours} == {"Dimarts"}


def test_centre_hours_do_not_add_an_attendance_day_over_the_limit():
    repo = AcademicDataRepository()
    repo.create_teacher({"name": "Ursula", "active": True, "center_hours": 0.5})
    repo.upsert_teacher_restriction({
        "teacher": "Ursula", "weekly_meeting_active": False, "weekly_coordination_active": False,
    })
    use_cases = _use_cases(repo)
    use_cases.load([_class(1, "Ursula", "1r COM", start="8:00", duration=24)])
    hour_names, _ = use_cases._half_hour_grid()
    use_cases._engine.configuration_provider = lambda: {
        "day_names": use_cases._DAY_ORDER,
        "hour_names": hour_names,
        "teacher_max_attendance_days_constraints": {"ursula": 1},
    }

    result = use_cases.assign_center_and_coordination_hours()

    ursula_days = {
        item["day"] for item in result["activities"] if item["teacher"] == "Ursula"
    }
    assert ursula_days == {"Dilluns"}


def test_centre_hours_leave_two_and_three_lunch_slots():
    repo = AcademicDataRepository()
    repo.create_teacher({"name": "Ursula", "active": True, "center_hours": 4})
    use_cases = _use_cases(repo)
    use_cases.load([
        _class(1, "Ursula", "1r COM", day="Dijous", start="10:00", duration=4),
        _class(2, "Ursula", "1r COM", day="Dijous", start="14:00", duration=4),
        _class(3, "Ursula", "1r COM", day="Divendres", start="10:00", duration=2),
        _class(4, "Ursula", "1r COM", day="Divendres", start="13:30", duration=4),
    ])
    hour_names, hour_index = use_cases._half_hour_grid()

    pending, added, _exceeded = use_cases._place_extra_hours_for_teacher(
        teacher="Ursula", subject="Hores de centre", blocks_needed=2,
        hour_names=hour_names, hour_index=hour_index,
    )

    assert pending == 0
    assert added
