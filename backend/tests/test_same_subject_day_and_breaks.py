"""Regressió de dues regles de l'horari:

1. Una assignatura no es pot repetir el mateix dia al mateix grup (cas real:
   2n COM). Fins ara només la feia complir el col·locador voraç; ara també el
   validador (moviments, compactació, acceptar proposta) i el solver.
2. Un descans de grup (forat de 30 min desat a `break_slots`) no el pot trepitjar
   cap assignatura: ni en moure activitats, ni en generar, ni en compactar.
"""

from __future__ import annotations

from application.live_schedule_use_cases import LiveScheduleUseCases
from application.scheduler_use_cases import SchedulerUseCases
from repositories.academic_data_repository import AcademicDataRepository
from repositories.working_timetable_repository import WorkingTimetableRepository, WorkingTimetableSnapshot
from scheduler_engine.engine import SchedulerEngine
from scheduler_engine.models import Activity, Schedule, ScheduleProposal


def _engine_conflicts(activities, **configuration):
    schedule = Schedule()
    for activity in activities:
        schedule.add(activity)
    schedule.configuration = configuration
    return SchedulerEngine().validate(schedule)


def _act(activity_id, subject, start, group="2n COM", day="Dilluns", teacher=None, duration=2, fixed=False):
    return Activity(
        id=activity_id,
        teacher=teacher or f"T{activity_id}",
        subject=subject,
        group=group,
        room=f"R{activity_id}",
        day=day,
        start=start,
        duration=duration,
        fixed=fixed,
    )


def _same_subject(conflicts):
    return [c for c in conflicts if c.type == "group_same_subject_day"]


# --- 1. Mateixa assignatura el mateix dia --------------------------------------


def test_same_subject_twice_the_same_day_is_a_conflict():
    conflicts = _engine_conflicts([_act(1, "Mòdul", "8:00", teacher="Mateix"), _act(2, "Mòdul", "13:00", teacher="Mateix")])
    assert len(_same_subject(conflicts)) == 1
    assert "2n COM" in _same_subject(conflicts)[0].message


def test_same_subject_on_different_days_is_fine():
    conflicts = _engine_conflicts([_act(1, "Mòdul", "8:00"), _act(2, "Mòdul", "8:00", day="Dimarts")])
    assert _same_subject(conflicts) == []


def test_same_subject_in_different_groups_is_fine():
    conflicts = _engine_conflicts([_act(1, "Mòdul", "8:00"), _act(2, "Mòdul", "8:00", group="1r COM")])
    assert _same_subject(conflicts) == []


def test_comma_combined_group_counts_for_each_individual_group():
    conflicts = _engine_conflicts([_act(1, "Foto", "15:00", group="GI, GP", teacher="Mateix"), _act(2, "Foto", "17:00", group="GI", teacher="Mateix")])
    assert len(_same_subject(conflicts)) >= 1


def test_quarter_pair_is_exempt():
    conflicts = _engine_conflicts([_act(1, "Audio 1Q", "8:00"), _act(2, "Audio 2Q", "8:00")])
    assert _same_subject(conflicts) == []


def test_declared_consecutive_pair_is_exempt():
    pairs = [{"a": ("GPP", "2n COM", "Eli"), "b": ("GPP", "2n COM", "Jordi")}]
    conflicts = _engine_conflicts(
        [_act(1, "GPP", "8:00", teacher="Eli"), _act(2, "GPP", "9:00", teacher="Jordi")],
        consecutive_pairs=pairs,
    )
    assert _same_subject(conflicts) == []


def test_non_class_activities_and_tutoria_are_exempt():
    conflicts = _engine_conflicts(
        [
            _act(1, "Coordinació", "8:00"),
            _act(2, "Coordinació", "10:00"),
            _act(3, "Tutoria", "12:00"),
            _act(4, "Tutoria", "14:00"),
        ]
    )
    assert _same_subject(conflicts) == []


def test_two_fixed_classes_are_exempt_but_fixed_plus_flexible_is_not():
    both_fixed = _engine_conflicts([_act(1, "Mòdul", "8:00", fixed=True, teacher="Mateix"), _act(2, "Mòdul", "10:00", fixed=True, teacher="Mateix")])
    assert _same_subject(both_fixed) == []
    mixed = _engine_conflicts([_act(1, "Mòdul", "8:00", fixed=True, teacher="Mateix"), _act(2, "Mòdul", "10:00", teacher="Mateix")])
    assert len(_same_subject(mixed)) == 1


def test_split_group_with_different_teachers_is_exempt():
    conflicts = _engine_conflicts(
        [_act(1, "Taller", "8:00", teacher="A"), _act(2, "Taller", "8:00", teacher="B")],
        split_groups={"2n COM"},
    )
    assert _same_subject(conflicts) == []


def test_live_move_onto_a_day_with_the_same_subject_is_rejected():
    use_cases = _build_live_use_cases()
    use_cases.load(
        [
            {"id": 1, "teacher": "Eli", "subject": "Mòdul", "group": "2n COM", "room": "R1",
             "day": "Dilluns", "start": "8:00", "duration": 2},
            {"id": 2, "teacher": "Eli", "subject": "Mòdul", "group": "2n COM", "room": "R2",
             "day": "Dimarts", "start": "8:00", "duration": 2},
        ]
    )
    rejected = use_cases.move(2, "Dilluns", "14:00")
    assert rejected["ok"] is False
    assert any(c["type"] == "group_same_subject_day" for c in rejected["conflicts"])

    accepted = use_cases.move(2, "Dimecres", "14:00")
    assert accepted["ok"] is True


def test_live_move_can_repeat_gpp_on_the_same_day():
    use_cases = _build_live_use_cases()
    use_cases.load(
        [
            {"id": 1, "teacher": "Eli", "subject": "GPP", "group": "2n COM", "room": "R1",
             "day": "Dilluns", "start": "8:00", "duration": 2},
            {"id": 2, "teacher": "Eli", "subject": "GPP", "group": "2n COM", "room": "R2",
             "day": "Dimarts", "start": "8:00", "duration": 2},
        ]
    )

    result = use_cases.move(2, "Dilluns", "13:00")

    assert result["ok"] is True


# --- 2. Descansos --------------------------------------------------------------


class _InMemoryRepo(WorkingTimetableRepository):
    def __init__(self) -> None:
        self._snapshot = WorkingTimetableSnapshot()

    def load_snapshot(self) -> WorkingTimetableSnapshot:
        return self._snapshot

    def save_snapshot(self, snapshot: WorkingTimetableSnapshot) -> None:
        self._snapshot = snapshot


_TIME_LABELS = {
    "day_names": ["Monday", "Tuesday", "Wednesday", "Dilluns", "Dimarts", "Dimecres"],
    "hour_names": [f"{8 + index // 2}:{'00' if index % 2 == 0 else '30'}" for index in range(27)],
}


def _build_live_use_cases() -> LiveScheduleUseCases:
    """Com a l'app real: `SchedulerUseCases` connecta el proveïdor de configuració
    (restriccions, descansos, parelles consecutives) al motor compartit."""
    engine = SchedulerEngine()
    academic_repo = AcademicDataRepository()
    working_repo = _InMemoryRepo()
    use_cases = LiveScheduleUseCases(
        engine=engine,
        working_timetable_repo=working_repo,
        academic_data_repo=academic_repo,
    )
    use_cases.scheduler = SchedulerUseCases(
        requirement_repo=None,
        scheduler_engine=engine,
        proposal_store={},
        time_labels=_TIME_LABELS,
        academic_data_repo=academic_repo,
        working_timetable_repo=working_repo,
    )
    return use_cases


def _class(activity_id, start, duration, day="Monday", group="1A"):
    return {
        "id": activity_id,
        "teacher": f"T{activity_id}",
        "subject": f"Mat{activity_id}",
        "group": group,
        "room": f"R{activity_id}",
        "day": day,
        "start": start,
        "duration": duration,
    }


def test_break_cannot_be_stepped_on_by_moving_a_class_onto_it():
    use_cases = _build_live_use_cases()
    use_cases.load([_class(1, "8:00", 2), _class(2, "10:00", 2), _class(3, "13:00", 2, day="Tuesday")])
    assert use_cases.toggle_group_break("1A", "Monday").get("active") is True

    restriction = next(r for r in use_cases._academic_data_repo.list_group_restrictions() if r["group"] == "1A")
    day, start = restriction["break_slots"][0].split(" ", 1)

    result = use_cases.move(3, day, start)
    assert result["ok"] is False
    assert any(c["type"] == "group_break" for c in result["conflicts"])


def test_break_slot_is_blocked_for_generation_and_compaction():
    use_cases = _build_live_use_cases()
    use_cases.load([_class(1, "8:00", 2), _class(2, "10:00", 2)])
    assert use_cases.toggle_group_break("1A", "Monday").get("active") is True

    restrictions = use_cases._academic_data_repo.active_group_restrictions()
    blocked = use_cases.scheduler._build_blocked_activities_from_restrictions([], restrictions)
    assert any((a.metadata or {}).get("constraint") == "group_break" for a in blocked)

    config = use_cases.scheduler._compute_configuration()
    assert config["group_break_slots"].get("1a")
    assert any(slots for (kind, name), slots in config["blocked_slots"].items() if kind == "group")


def test_deactivating_a_break_still_compacts_the_classes():
    use_cases = _build_live_use_cases()
    use_cases.load([_class(1, "8:00", 2), _class(2, "10:00", 2)])
    use_cases.toggle_group_break("1A", "Monday")

    result = use_cases.toggle_group_break("1A", "Monday")

    assert result["ok"] is True and result["active"] is False
    restriction = next(r for r in use_cases._academic_data_repo.list_group_restrictions() if r["group"] == "1A")
    assert not restriction.get("break_slots") and not restriction.get("break_days")
    starts = {item["id"]: item["start"] for item in result["activities"]}
    assert starts[2] != "10:00"  # la classe posterior puja a omplir el forat


# --- 3. Solver -----------------------------------------------------------------


def test_solver_allows_same_subject_same_day_for_different_teachers():
    import pytest

    from backend.models.teaching_requirement import TeachingRequirement
    from backend.scheduler_engine.models import GenerationContext, SchoolCalendar
    from backend.scheduler_engine.solver_repair import solve_requirements, solver_available

    if not solver_available():
        pytest.skip("ortools no instal·lat")

    def requirement(req_id, teacher):
        return TeachingRequirement(
            id=req_id,
            group_id="2n COM",
            subject_id="Mòdul",
            teacher_id=teacher,
            weekly_hours=2.0,
            min_days=1,
            max_days=1,
            min_block_duration=0.5,
            max_consecutive_hours=2.0,
            allow_half_hour_blocks=False,
            preferred_rooms=[],
        )

    context = GenerationContext(
        school_calendar=SchoolCalendar(days=[0, 1], periods_per_day=12),
        existing_scheduled_activities=(),
        configuration={},
    )
    placements = solve_requirements([requirement("a", "Eli"), requirement("b", "Jordi")], context, time_limit_s=5.0)

    assert placements is not None and len(placements) == 2
    assert len({day for (_idx, _order, _dur, day, _start) in placements}) == 1


def _solver_requirement(req_id, teacher, subject="Mòdul", group="2n COM"):
    from backend.models.teaching_requirement import TeachingRequirement

    return TeachingRequirement(
        id=req_id,
        group_id=group,
        subject_id=subject,
        teacher_id=teacher,
        weekly_hours=2.0,
        min_days=1,
        max_days=1,
        min_block_duration=0.5,
        max_consecutive_hours=2.0,
        allow_half_hour_blocks=False,
        preferred_rooms=[],
    )


def _placed_class(subject, group, teacher, day, first_period, duration):
    from backend.models.teaching_block import TeachingBlock
    from backend.scheduler_engine.models import ScheduledActivity, TimeSlot

    return ScheduledActivity(
        teaching_block=TeachingBlock(
            id=f"placed-{subject}",
            duration=0.5,
            order=1,
            duration_blocks=duration,
            metadata={"subject": subject, "group_id": group, "group": group},
        ),
        day=day,
        start_timeslot=TimeSlot(day=day, period=first_period),
        duration=duration,
        teacher_id=teacher,
        group_id=group,
        metadata={},
    )


def test_solver_does_not_repeat_a_subject_already_placed_that_day():
    import pytest

    from backend.scheduler_engine.models import GenerationContext, SchoolCalendar
    from backend.scheduler_engine.solver_repair import solve_requirements, solver_available

    if not solver_available():
        pytest.skip("ortools no instal·lat")

    placed = _placed_class("Mòdul", "2n COM", "Eli", day=0, first_period=0, duration=4)

    only_that_day = GenerationContext(
        school_calendar=SchoolCalendar(days=[0], periods_per_day=12),
        existing_scheduled_activities=(placed,),
        configuration={},
    )
    # Cap dia sense repetir: es col·loca igualment i la infracció es notifica
    forced = solve_requirements([_solver_requirement("b", "Eli")], only_that_day, time_limit_s=10.0)
    assert forced and forced.violations == [("same_subject", "2n COM", "Mòdul", 0)]

    with_second_day = GenerationContext(
        school_calendar=SchoolCalendar(days=[0, 1], periods_per_day=12),
        existing_scheduled_activities=(placed,),
        configuration={},
    )
    placements = solve_requirements([_solver_requirement("b", "Eli")], with_second_day, time_limit_s=5.0)
    assert placements is not None
    assert [day for (_i, _o, _d, day, _s) in placements] == [1]


def test_solver_allows_the_same_day_for_a_declared_consecutive_pair():
    import pytest

    from backend.scheduler_engine.models import GenerationContext, SchoolCalendar
    from backend.scheduler_engine.solver_repair import solve_requirements, solver_available

    if not solver_available():
        pytest.skip("ortools no instal·lat")

    placed = _placed_class("Mòdul", "2n COM", "Eli", day=0, first_period=0, duration=4)
    context = GenerationContext(
        school_calendar=SchoolCalendar(days=[0], periods_per_day=12),
        existing_scheduled_activities=(placed,),
        configuration={"consecutive_pairs": [{"a": ("Mòdul", "2n COM", "Eli"), "b": ("Mòdul", "2n COM", "Jordi")}]},
    )
    assert solve_requirements([_solver_requirement("b", "Jordi")], context, time_limit_s=5.0) is not None


def test_solver_allows_gpp_to_repeat_on_the_same_day():
    import pytest

    from backend.scheduler_engine.models import GenerationContext, SchoolCalendar
    from backend.scheduler_engine.solver_repair import solve_requirements, solver_available

    if not solver_available():
        pytest.skip("ortools no instal·lat")

    context = GenerationContext(
        school_calendar=SchoolCalendar(days=[0], periods_per_day=12),
        existing_scheduled_activities=(),
        configuration={},
    )
    placements = solve_requirements(
        [
            _solver_requirement("a", "Alfred", subject="GPP", group="2n APGI"),
            _solver_requirement("b", "Alfred", subject="GPP", group="2n APGI"),
        ],
        context,
        time_limit_s=5.0,
    )

    assert placements is not None and len(placements) == 2
    assert not [violation for violation in placements.violations if violation[0] == "same_subject"]


def test_solver_allows_audiovisual_twice_in_2n_apgi_when_a_break_is_between():
    import pytest

    from backend.scheduler_engine.models import GenerationContext, SchoolCalendar
    from backend.scheduler_engine.solver_repair import solve_requirements, solver_available

    if not solver_available():
        pytest.skip("ortools no instal·lat")

    placed = _placed_class("Llenguatge audiovisual", "2n APGI", "Alfred", day=0, first_period=0, duration=4)
    rest = _placed_class("Descans", "2n APGI", "", day=0, first_period=4, duration=1)
    context = GenerationContext(
        school_calendar=SchoolCalendar(days=[0], periods_per_day=12),
        existing_scheduled_activities=(placed, rest),
        configuration={
            "day_names": ["Dilluns"],
            "hour_names": [f"{8 + index // 2}:{'00' if index % 2 == 0 else '30'}" for index in range(12)],
            "break_slots": {"2n apgi": ["Dilluns 10:00"]},
        },
    )

    placements = solve_requirements(
        [_solver_requirement("b", "Alfred", subject="Llenguatge audiovisual", group="2n APGI")],
        context,
        time_limit_s=5.0,
    )

    assert placements is not None
    assert not [violation for violation in placements.violations if violation[0] == "same_subject"]


def test_solver_places_audiovisual_assignments_on_both_sides_of_a_group_break():
    import pytest

    from backend.scheduler_engine.models import GenerationContext, SchoolCalendar
    from backend.scheduler_engine.solver_repair import solve_requirements, solver_available

    if not solver_available():
        pytest.skip("ortools no instal·lat")

    rest = _placed_class("Descans", "2n APGI", "", day=0, first_period=4, duration=1)
    context = GenerationContext(
        school_calendar=SchoolCalendar(days=[0], periods_per_day=12),
        existing_scheduled_activities=(rest,),
        configuration={
            "day_names": ["Dilluns"],
            "hour_names": [f"{8 + index // 2}:{'00' if index % 2 == 0 else '30'}" for index in range(12)],
            "break_slots": {"2n apgi": ["Dilluns 10:00"]},
        },
    )

    placements = solve_requirements(
        [
            _solver_requirement("a", "Alfred", subject="Llenguatge audiovisual", group="2n APGI"),
            _solver_requirement("b", "Alfred", subject="Llenguatge audiovisual", group="2n APGI"),
        ],
        context,
        time_limit_s=5.0,
    )

    assert placements is not None and len(placements) == 2
    assert not [violation for violation in placements.violations if violation[0] == "same_subject"]
    starts = sorted(start for _idx, _order, _duration, _day, start in placements)
    assert starts[0] < 4 < starts[1]


# --- 4. Pati automàtic i prioritat d'aules ---------------------------------------


def _pati_use_cases():
    uc = SchedulerUseCases.__new__(SchedulerUseCases)
    uc._time_labels = {
        "day_names": ["Dilluns", "Dimarts"],
        "hour_names": [f"{hour}:{minute:02d}" for hour in range(8, 22) for minute in (0, 30)],
    }
    uc._academic_data_repo = None
    return uc


def _starts(activities):
    return {a.id: a.start for a in activities}


def test_first_year_morning_group_gets_a_pati_when_more_than_4_hours_in_a_row():
    activities = [
        _act(1, "A", "8:00", group="1r COM", duration=4),
        _act(2, "B", "10:00", group="1r COM", duration=4),
        _act(3, "C", "12:00", group="1r COM", duration=2),
    ]
    _pati_use_cases()._insert_default_group_breaks(activities)
    # 5 h seguides: pati de 10:00 a 10:30 (cap al mig); les classes posteriors baixen 30 min
    assert _starts(activities) == {1: "8:00", 2: "10:30", 3: "12:30"}


def test_no_pati_when_the_day_has_at_most_3_hours_in_a_row():
    activities = [_act(1, "A", "8:00", group="1r APGI", duration=3), _act(2, "B", "9:30", group="1r APGI", duration=3)]
    _pati_use_cases()._insert_default_group_breaks(activities)
    assert _starts(activities) == {1: "8:00", 2: "9:30"}


def test_morning_group_gets_a_pati_with_more_than_3_hours_in_a_row():
    activities = [_act(1, "A", "8:00", group="1r APGI", duration=4), _act(2, "B", "10:00", group="1r APGI", duration=4)]
    _pati_use_cases()._insert_default_group_breaks(activities)
    assert _starts(activities) == {1: "8:00", 2: "10:30"}


def test_no_pati_when_a_gap_already_splits_the_day():
    activities = [
        _act(1, "A", "8:00", group="PFI", duration=6),
        _act(2, "B", "11:30", group="PFI", duration=6),
    ]
    _pati_use_cases()._insert_default_group_breaks(activities)
    assert _starts(activities) == {1: "8:00", 2: "11:30"}


def test_second_year_morning_groups_also_get_the_automatic_pati():
    activities = [_act(1, "A", "8:00", group="2n COM", duration=6), _act(2, "B", "11:00", group="2n COM", duration=6)]
    _pati_use_cases()._insert_default_group_breaks(activities)
    assert _starts(activities) == {1: "8:00", 2: "11:30"}


def test_afternoon_groups_do_not_get_the_automatic_morning_pati():
    activities = [_act(1, "A", "15:00", group="GP", duration=4), _act(2, "B", "17:00", group="GP", duration=4)]
    _pati_use_cases()._insert_default_group_breaks(activities)
    assert _starts(activities) == {1: "15:00", 2: "17:00"}


def test_accepting_proposal_does_not_save_its_automatic_group_breaks():
    live = _build_live_use_cases()
    uc = live.scheduler
    academic_repo = live._academic_data_repo
    academic_repo.upsert_group_restriction({
        "group": "1r COM",
        "break_days": [],
        "break_slots": [],
    })
    proposal = ScheduleProposal(
        id="proposal",
        activities=[
            _act(1, "A", "8:00", group="1r COM", duration=4),
            _act(2, "B", "10:30", group="1r COM", duration=4),
        ],
        metadata={"default_breaks": [["1r COM", "Dilluns", "Dilluns 10:00"]]},
    )
    uc._proposal_store[proposal.id] = proposal

    result = uc.accept_proposal(proposal.id)

    assert result["ok"] is True
    restriction = next(
        item for item in academic_repo.list_group_restrictions()
        if item["group"] == "1r COM"
    )
    assert restriction["break_days"] == []
    assert restriction["break_slots"] == []


def test_accepting_clears_a_stale_combined_group_break():
    academic_repo = AcademicDataRepository()
    academic_repo.upsert_group_restriction({
        "group": "GP",
        "break_days": ["Divendres"],
        "break_slots": ["Divendres 17:00"],
    })

    uc = SchedulerUseCases.__new__(SchedulerUseCases)
    uc._academic_data_repo = academic_repo
    uc._time_labels = {
        "day_names": ["Dilluns", "Dimarts", "Dimecres", "Dijous", "Divendres"],
        "hour_names": [f"{hour}:{minute:02d}" for hour in range(8, 22) for minute in (0, 30)],
    }

    uc._clear_stale_group_break_restrictions([
        _act(1, "Foto UF3", "17:00", group="GI, GP", day="Divendres", teacher="Noëlle", duration=4),
    ])

    restriction = next(
        item for item in academic_repo.list_group_restrictions()
        if item["group"] == "GP"
    )
    assert restriction["break_days"] == []
    assert restriction["break_slots"] == []


def test_final_proposal_repair_moves_shared_gi_gp_class_to_a_day_edge():
    from backend.scheduler_engine.generator import SchedulerGenerator
    from backend.scheduler_engine.models import GenerationContext, SchoolCalendar
    from backend.scheduler_engine.shared_group_rules import is_shared_gi_gp_day_edge

    live = _build_live_use_cases()
    uc = live.scheduler
    hour_names = _TIME_LABELS["hour_names"]
    activities = [
        _act(1, "Abans GP", hour_names[14], group="GP", day="Monday", teacher="T1"),
        _act(2, "Abans GI", hour_names[14], group="GI", day="Monday", teacher="T2"),
        _act(3, "Compartida", hour_names[18], group="GI, GP", day="Monday", teacher="T3"),
        _act(4, "Després GP", hour_names[20], group="GP", day="Monday", teacher="T4"),
        _act(5, "Després GI", hour_names[20], group="GI", day="Monday", teacher="T5"),
    ]
    context = GenerationContext(
        school_calendar=SchoolCalendar(days=[0], periods_per_day=len(hour_names)),
        configuration={"day_names": _TIME_LABELS["day_names"], "hour_names": hour_names},
    )
    initial_intervals = [
        (item.group, 0, hour_names.index(item.start), item.duration) for item in activities
    ]
    assert not is_shared_gi_gp_day_edge(
        "GI, GP", 0, hour_names.index(activities[2].start), activities[2].duration, initial_intervals
    )

    repaired = uc._repair_shared_gi_gp_day_edges(activities, SchedulerGenerator(), context)

    shared = next(item for item in repaired if item.subject == "Compartida")
    intervals = [(item.group, 0, hour_names.index(item.start), item.duration) for item in repaired]
    assert is_shared_gi_gp_day_edge(
        shared.group, 0, hour_names.index(shared.start), shared.duration, intervals
    )


def test_requirements_with_an_assigned_room_are_ordered_first():
    from backend.scheduler_engine.generator import SchedulerGenerator
    from backend.scheduler_engine.models import GenerationContext, SchoolCalendar

    plain = _solver_requirement("plain", "Ana", subject="Dibuix", group="1r COM")
    taller = _solver_requirement("taller", "Jordi", subject="Taller", group="2n COM")
    taller.preferred_rooms = ["Taller"]
    context = GenerationContext(
        school_calendar=SchoolCalendar(days=[0], periods_per_day=12),
        existing_scheduled_activities=(),
        configuration={},
    )
    ordered = [r.id for r in SchedulerGenerator._prioritize_consecutive_requirements([plain, taller], context)]
    assert ordered == ["taller", "plain"]


def test_solver_leaves_out_only_the_requirement_without_any_valid_slot():
    import pytest

    from backend.scheduler_engine.models import GenerationContext, SchoolCalendar
    from backend.scheduler_engine.solver_repair import solve_requirements, solver_available

    if not solver_available():
        pytest.skip("ortools no instal·lat")

    # Josep ocupat tot el dia: el seu requeriment no té cap franja possible
    placed = _placed_class("Altra", "1r APGI", "Josep", day=0, first_period=0, duration=12)
    context = GenerationContext(
        school_calendar=SchoolCalendar(days=[0], periods_per_day=12),
        existing_scheduled_activities=(placed,),
        configuration={},
    )
    impossible = _solver_requirement("x", "Josep", subject="Tipografia", group="GP")
    possible = _solver_requirement("y", "Ana", subject="Dibuix", group="1r COM")
    placements = solve_requirements([impossible, possible], context, time_limit_s=5.0)
    assert placements is not None
    assert {index for (index, *_rest) in placements} == {1}


def test_accepting_a_proposal_is_allowed_when_only_relaxed_rules_are_broken():
    from types import SimpleNamespace

    from scheduler_engine.models import Conflict

    class _Engine:
        def __init__(self, conflicts):
            self._conflicts = conflicts
            self.loaded = None

        def validate(self, _schedule):
            return self._conflicts

        def load(self, schedule):
            self.loaded = schedule

    def accept(conflicts):
        uc = SchedulerUseCases.__new__(SchedulerUseCases)
        uc._scheduler_engine = _Engine(conflicts)
        uc._proposal_store = {"p": SimpleNamespace(metadata={}, activities=[])}
        uc._build_schedule = lambda activities: object()
        uc._persist_active_schedule = lambda clear_proposal=False: None
        return uc.accept_proposal("p")

    soft = [Conflict(type="group_same_subject_day", message="Taller repetit", day="Divendres", start="13:00", activities=[1, 2])]
    result = accept(soft)
    assert result["ok"] is True and len(result["unmet"]) == 1

    hard = soft + [Conflict(type="teacher_conflict", message="Professor ocupat", day="Dilluns", start="8:00", activities=[3])]
    refused = accept(hard)
    assert refused["ok"] is False and [c["type"] for c in refused["conflicts"]] == ["teacher_conflict"]
def test_same_subject_same_day_allowed_with_different_teacher():
    conflicts = _engine_conflicts([
        _act(1, "Projecte Integrat", "15:00", group="GI", day="Dijous", teacher="Cristina", duration=2),
        _act(2, "Projecte Integrat", "16:30", group="GI", day="Dijous", teacher="Sònia", duration=4),
    ])
    assert not [c for c in conflicts if c.type == "group_same_subject_day"]


def test_same_subject_same_day_same_teacher_still_conflicts():
    conflicts = _engine_conflicts([
        _act(1, "Projecte Integrat", "15:00", group="GI", day="Dijous", teacher="Cristina", duration=2),
        _act(2, "Projecte Integrat", "16:30", group="GI", day="Dijous", teacher="Cristina", duration=4),
    ])
    assert [c for c in conflicts if c.type == "group_same_subject_day"]


def test_same_subject_same_day_different_teachers_no_conflict():
    conflicts = _engine_conflicts([
        _act(1, "Projecte Integrat", "15:00", group="GI", day="Dijous", teacher="Cristina", duration=1),
        _act(2, "Projecte Integrat", "16:30", group="GI", day="Dijous", teacher="Sònia", duration=2),
    ])
    assert not [c for c in conflicts if c.type == "group_same_subject_day"]


def test_gpp_can_repeat_on_the_same_day_with_the_same_teacher():
    conflicts = _engine_conflicts([
        _act(1, "GPP", "8:00", group="2n COM", day="Dijous", teacher="Mateix"),
        _act(2, "GPP", "13:00", group="2n COM", day="Dijous", teacher="Mateix"),
    ])
    assert not [c for c in conflicts if c.type == "group_same_subject_day"]


def test_placement_strategy_allows_gpp_to_repeat_on_the_same_day():
    from backend.models.teaching_block import TeachingBlock
    from backend.scheduler_engine.models import TimeSlot
    from backend.scheduler_engine.placement_strategy import GreedyPlacementStrategy

    candidate = TeachingBlock(
        id="gpp-second",
        duration=1,
        order=1,
        duration_blocks=2,
        preferred_teacher_id="Mateix",
        metadata={"subject": "GPP", "group_id": "2n COM"},
    )
    existing = _placed_class("GPP", "2n COM", "Mateix", day=0, first_period=0, duration=2)

    assert not GreedyPlacementStrategy()._group_same_subject_day_conflict_exists(
        candidate, 0, TimeSlot(day=0, period=4), [existing]
    )


def test_same_subject_same_day_same_teacher_with_group_break_no_conflict():
    conflicts = _engine_conflicts(
        [
            _act(1, "Mòdul", "8:00", group="2n COM", day="Dijous", teacher="Mateix", duration=2),
            _act(2, "Mòdul", "11:00", group="2n COM", day="Dijous", teacher="Mateix", duration=2),
        ],
        break_slots={"2n com": ["Dijous 10:00"]},
    )
    assert not [c for c in conflicts if c.type == "group_same_subject_day"]


def test_audiovisual_in_2n_apgi_can_repeat_with_a_group_break_between():
    conflicts = _engine_conflicts(
        [
            _act(1, "Llenguatge audiovisual", "8:00", group="2n APGI", day="Dijous", teacher="Mateix", duration=2),
            _act(2, "Llenguatge audiovisual", "11:00", group="2n APGI", day="Dijous", teacher="Mateix", duration=2),
        ],
        break_slots={"2n apgi": ["Dijous 10:00"]},
    )
    assert not [c for c in conflicts if c.type == "group_same_subject_day"]


def test_audiovisual_in_2n_apgi_still_conflicts_without_a_group_break():
    conflicts = _engine_conflicts([
        _act(1, "Llenguatge audiovisual", "8:00", group="2n APGI", day="Dijous", teacher="Mateix"),
        _act(2, "Llenguatge audiovisual", "13:00", group="2n APGI", day="Dijous", teacher="Mateix"),
    ])
    assert [c for c in conflicts if c.type == "group_same_subject_day"]


def test_support_activity_is_contained_and_does_not_conflict():
    support_pair = [{
        "main": ("Obra Final", "2n APGI", "Inno"),
        "support": ("Obra Final", "2n APGI", "Bego"),
    }]
    main = _act(1, "Obra Final", "15:00", group="2n APGI", day="Divendres", teacher="Inno", duration=4)
    support = _act(2, "Obra Final", "15:00", group="2n APGI", day="Divendres", teacher="Bego", duration=2)

    conflicts = _engine_conflicts([main, support], support_pairs=support_pair)

    assert not [c for c in conflicts if c.type in {"teacher_conflict", "group_conflict", "group_same_subject_day"}]


def test_support_teacher_cannot_have_another_class_in_the_supported_slot():
    support_pair = [{
        "main": ("Obra Final", "2n APGI", "Inno"),
        "support": ("Obra Final", "2n APGI", "Bego"),
    }]
    conflicts = _engine_conflicts(
        [
            _act(1, "Obra Final", "15:00", group="2n APGI", teacher="Inno", duration=4),
            _act(2, "Obra Final", "15:00", group="2n APGI", teacher="Bego", duration=2),
            _act(3, "Mòdul", "15:30", group="1r APGI", teacher="Bego", duration=2),
        ],
        support_pairs=support_pair,
    )

    assert any(c.type == "teacher_conflict" for c in conflicts)


def test_moving_a_quarter_activity_moves_and_validates_its_partner():
    use_cases = _build_live_use_cases()
    use_cases.load([
        {"id": 1, "teacher": "Alfred", "subject": "Mitjans informàtics 1Q", "group": "2n APGI",
         "room": "R1", "day": "Divendres", "start": "11:30", "duration": 4},
        {"id": 2, "teacher": "Alfred", "subject": "Packaging 2Q", "group": "2n APGI",
         "room": "R1", "day": "Divendres", "start": "13:00", "duration": 4},
    ])

    result = use_cases.move(1, "Divendres", "10:30")

    assert result["ok"] is True
    activities = {item["id"]: item for item in use_cases.state()["activities"]}
    assert activities[1]["start"] == "10:30"
    assert activities[2]["start"] == "10:30"


def test_center_hours_activity_can_be_moved():
    use_cases = _build_live_use_cases()
    use_cases.load([
        {"id": 1, "teacher": "Ana", "subject": "Hores de centre", "group": "",
         "room": "", "day": "Dilluns", "start": "10:00", "duration": 2},
    ])

    result = use_cases.move(1, "Dimarts", "11:00")

    assert result["ok"] is True
    activities = use_cases.state()["activities"]
    assert activities[0]["day"] == "Dimarts"
    assert activities[0]["start"] == "11:00"