import pytest

from backend.application.scheduler_use_cases import SchedulerUseCases
from backend.repositories.academic_data_repository import AcademicDataRepository
from backend.repositories.requirement_repository import RequirementRepository
from backend.scheduler_engine.engine import SchedulerEngine
from backend.scheduler_engine.models import SchoolCalendar
from backend.services.requirement_service import RequirementService


def test_scheduler_use_cases_respects_injected_school_calendar() -> None:
    repo = RequirementRepository()
    service = RequirementService(repo)
    requirement = service.create(
        {
            "group_id": "g1",
            "subject_id": "s1",
            "teacher_id": "t1",
            "weekly_hours": 2.0,
            "min_days": 1,
            "max_days": 1,
            "min_block_duration": 1.0,
            "max_consecutive_hours": 2.0,
            "allow_half_hour_blocks": False,
        }
    )
    use_cases = SchedulerUseCases(
        requirement_repo=repo,
        scheduler_engine=SchedulerEngine(),
        proposal_store={},
        school_calendar=SchoolCalendar(days=[0], periods_per_day=1),
    )

    with pytest.raises(RuntimeError):
        use_cases.generate_proposals([requirement.id])


def test_academic_assignment_priority_is_elevated_when_any_teacher_is_restricted() -> None:
    use_cases = SchedulerUseCases(
        requirement_repo=RequirementRepository(),
        scheduler_engine=SchedulerEngine(),
        proposal_store={},
        school_calendar=SchoolCalendar(days=[0], periods_per_day=1),
        academic_data_repo=AcademicDataRepository(),
    )

    requirement = use_cases._build_requirement_from_assignment(
        1,
        {
            "teacher": "Ana, Biel",
            "subject": "Dibuix",
            "group": "1A",
            "weekly_hours": 2.0,
            "min_block_duration": 0.5,
            "max_consecutive_hours": 2.0,
        },
        {"Biel"},
        set(),
    )

    assert requirement.priority == 1
    assert requirement.fixed_teacher is True


def test_academic_assignment_priority_is_elevated_when_group_is_restricted() -> None:
    use_cases = SchedulerUseCases(
        requirement_repo=RequirementRepository(),
        scheduler_engine=SchedulerEngine(),
        proposal_store={},
        school_calendar=SchoolCalendar(days=[0], periods_per_day=1),
        academic_data_repo=AcademicDataRepository(),
    )

    requirement = use_cases._build_requirement_from_assignment(
        1,
        {
            "teacher": "Ana",
            "subject": "Dibuix",
            "group": "1A",
            "weekly_hours": 2.0,
            "min_block_duration": 0.5,
            "max_consecutive_hours": 2.0,
        },
        set(),
        {"1A"},
    )

    assert requirement.priority == 1
    assert requirement.fixed_teacher is False


def test_max_session_days_from_academic_data_limits_block_splitting() -> None:
    """Una assignatura de 2h amb max_session_days=1 a les dades acadèmiques
    ha de generar un requirement amb max_days=1 (un sol bloc de 2h), no
    caure en el 5 per defecte i acabar partida en dies diferents."""
    use_cases = SchedulerUseCases(
        requirement_repo=RequirementRepository(),
        scheduler_engine=SchedulerEngine(),
        proposal_store={},
        school_calendar=SchoolCalendar(days=[0], periods_per_day=1),
        academic_data_repo=AcademicDataRepository(),
    )

    requirement = use_cases._build_requirement_from_assignment(
        1,
        {
            "teacher": "Ana",
            "subject": "Dibuix",
            "group": "1A",
            "weekly_hours": 2.0,
            "min_block_duration": 0.5,
            "max_consecutive_hours": 2.0,
            "max_session_days": "1",
        },
        set(),
        set(),
    )

    assert requirement.max_days == 1


def test_ed_absence_days_prefer_classes_for_the_other_director_not_the_secretary() -> None:
    repo = AcademicDataRepository()
    teachers = ("Eli Ramos", "Cristina Puig", "Núria Soler")
    for name in teachers:
        repo.create_teacher({"name": name, "coordination_name": "ED"})

    days = ["Dilluns", "Dimarts", "Dimecres", "Dijous", "Divendres"]
    hours = ["8:00", "8:30", "9:00"]
    repo.upsert_teacher_restriction(
        {"teacher": "Eli Ramos", "unavailable_slots": ["Dilluns-8:00", "Dilluns-8:30"]}
    )
    repo.upsert_teacher_restriction(
        {
            "teacher": "Cristina Puig",
            "unavailable_slots": [
                "Divendres-8:00",
                "Divendres-8:30",
                "Dijous-8:00",
            ],
        }
    )
    repo.upsert_teacher_restriction(
        {"teacher": "Núria Soler", "unavailable_slots": ["Dimecres-8:00", "Dimecres-8:30"]}
    )
    use_cases = SchedulerUseCases(
        requirement_repo=RequirementRepository(),
        scheduler_engine=SchedulerEngine(),
        proposal_store={},
        school_calendar=SchoolCalendar(days=list(range(5)), periods_per_day=2),
        time_labels={"day_names": days, "hour_names": hours},
        academic_data_repo=repo,
    )

    requirements = [
        use_cases._build_requirement_from_assignment(
            index,
            {
                "teacher": name,
                "subject": "Dibuix",
                "group": "1A",
                "weekly_hours": 1.0,
                "min_block_duration": 0.5,
                "max_consecutive_hours": 1.0,
                "preferred_day": "Dimarts" if name == "Eli Ramos" else "",
            },
            set(),
            set(),
        )
        for index, name in enumerate(teachers, start=1)
    ]

    use_cases._apply_ed_absence_teaching_preferences(
        requirements, repo.active_teacher_restrictions(), days, hours
    )

    assert requirements[0].preferred_days == "Dimarts, Divendres"
    assert requirements[1].preferred_days == "Dilluns"
    assert requirements[2].preferred_days is None


def test_max_session_days_field_is_used_when_present() -> None:
    """Si les dades acadèmiques venen amb `max_session_days`, aquest valor
    és el que ha de decidir com es reparteix el bloc i no el default de 1."""
    use_cases = SchedulerUseCases(
        requirement_repo=RequirementRepository(),
        scheduler_engine=SchedulerEngine(),
        proposal_store={},
        school_calendar=SchoolCalendar(days=[0], periods_per_day=1),
        academic_data_repo=AcademicDataRepository(),
    )

    requirement = use_cases._build_requirement_from_assignment(
        1,
        {
            "teacher": "Ana",
            "subject": "Dibuix",
            "group": "1A",
            "weekly_hours": 3.0,
            "min_block_duration": 0.5,
            "max_consecutive_hours": 2.0,
            "max_session_days": "2",
        },
        set(),
        set(),
    )

    assert requirement.max_days == 2


def test_max_session_days_missing_falls_back_to_default() -> None:
    """Sense max_session_days configurat, per defecte no es reparteix
    (max_days=1): una casella buida vol dir "va tot en un sol bloc"."""
    use_cases = SchedulerUseCases(
        requirement_repo=RequirementRepository(),
        scheduler_engine=SchedulerEngine(),
        proposal_store={},
        school_calendar=SchoolCalendar(days=[0], periods_per_day=1),
        academic_data_repo=AcademicDataRepository(),
    )

    requirement = use_cases._build_requirement_from_assignment(
        1,
        {
            "teacher": "Ana",
            "subject": "Dibuix",
            "group": "1A",
            "weekly_hours": 2.0,
            "min_block_duration": 0.5,
            "max_consecutive_hours": 2.0,
        },
        set(),
        set(),
    )

    assert requirement.max_days == 1


def test_preferred_teacher_availability_accepts_excel_slot_format() -> None:
    use_cases = SchedulerUseCases(
        requirement_repo=RequirementRepository(),
        scheduler_engine=SchedulerEngine(),
        proposal_store={},
        school_calendar=SchoolCalendar(days=[0], periods_per_day=1),
        academic_data_repo=AcademicDataRepository(),
        time_labels={
            "day_names": ["Dilluns", "Dimarts"],
            "hour_names": ["8:00", "8:30"],
        },
    )

    blocked_slots = use_cases._expand_preferred_availability_to_blocked_slots(
        ["Dilluns 8:00", "Dilluns 8:30"],
        ["Dilluns", "Dimarts"],
        ["8:00", "8:30"],
    )

    assert "Dilluns 8:00" not in blocked_slots
    assert "Dilluns 8:30" not in blocked_slots
    assert "Dimarts 8:00" in blocked_slots
    assert "Dimarts 8:30" in blocked_slots


def test_unavailable_teacher_slots_accept_hyphenated_format() -> None:
    use_cases = SchedulerUseCases(
        requirement_repo=RequirementRepository(),
        scheduler_engine=SchedulerEngine(),
        proposal_store={},
        school_calendar=SchoolCalendar(days=[0], periods_per_day=1),
        academic_data_repo=AcademicDataRepository(),
        time_labels={"day_names": ["Dilluns"], "hour_names": ["8:00"]},
    )

    blocked = use_cases._build_blocked_activities_from_restrictions(
        [{"teacher": "Carme", "unavailable_slots": ["Dilluns-8:00"]}],
        [],
    )

    assert len(blocked) == 1
    assert blocked[0].teacher_id == "Carme"
    assert blocked[0].day == 0
    assert blocked[0].start_timeslot.period == 0


def _priority_use_cases() -> SchedulerUseCases:
    return SchedulerUseCases(
        requirement_repo=RequirementRepository(),
        scheduler_engine=SchedulerEngine(),
        proposal_store={},
        school_calendar=SchoolCalendar(days=[0], periods_per_day=1),
        academic_data_repo=AcademicDataRepository(),
    )


_BASE_ASSIGNMENT = {
    "teacher": "Ana",
    "subject": "Dibuix",
    "group": "1A",
    "weekly_hours": 2.0,
    "min_block_duration": 0.5,
    "max_consecutive_hours": 2.0,
}


def test_academic_assignment_priority_is_elevated_when_room_is_assigned() -> None:
    requirement = _priority_use_cases()._build_requirement_from_assignment(
        1, {**_BASE_ASSIGNMENT, "preferred_room": "Aula 3D"}, set(), set()
    )

    assert requirement.priority == 1


def test_academic_assignment_priority_is_elevated_when_teacher_has_max_days() -> None:
    requirement = _priority_use_cases()._build_requirement_from_assignment(
        1, {**_BASE_ASSIGNMENT, "teacher": "Ana, Biel"}, set(), set(), {"biel"}
    )

    assert requirement.priority == 1


def test_academic_assignment_priority_stays_default_without_room_or_max_days() -> None:
    requirement = _priority_use_cases()._build_requirement_from_assignment(
        1, dict(_BASE_ASSIGNMENT), set(), set(), {"biel"}
    )

    assert requirement.priority == 2


def _scarce_days_fixture():
    from backend.models.teaching_block import TeachingBlock
    from backend.models.teaching_requirement import TeachingRequirement
    from backend.scheduler_engine.models import ScheduledActivity, TimeSlot

    use_cases = SchedulerUseCases(
        requirement_repo=RequirementRepository(),
        scheduler_engine=SchedulerEngine(),
        proposal_store={},
        school_calendar=SchoolCalendar(days=[0, 1, 2, 3, 4], periods_per_day=8),
        academic_data_repo=AcademicDataRepository(),
    )

    def requirement(
        req_id,
        teacher,
        group,
        priority=1,
        weekly_hours=1.0,
        max_days=1,
        preferred_rooms=None,
    ):
        return TeachingRequirement(
            id=req_id,
            group_id=group,
            subject_id=req_id,
            teacher_id=teacher,
            weekly_hours=weekly_hours,
            min_days=1,
            max_days=max_days,
            min_block_duration=1.0,
            max_consecutive_hours=weekly_hours,
            allow_half_hour_blocks=False,
            priority=priority,
            preferred_rooms=preferred_rooms or [],
        )

    def blocked(group_id=None, teacher_id=None, days=(), periods=range(8)):
        activities = []
        for day in days:
            for period in periods:
                activities.append(
                    ScheduledActivity(
                        teaching_block=TeachingBlock(
                            id=f"b-{group_id}-{teacher_id}-{day}-{period}",
                            duration=0.5,
                            order=0,
                            duration_blocks=1,
                            metadata={"synthetic": True},
                        ),
                        day=day,
                        start_timeslot=TimeSlot(day=day, period=period),
                        duration=1,
                        room_id="",
                        teacher_id=teacher_id,
                        group_id=group_id,
                        metadata={"synthetic": True},
                    )
                )
        return activities

    return use_cases, requirement, blocked


def test_scarce_days_requirement_goes_first_for_teacher_with_max_days() -> None:
    use_cases, requirement, blocked = _scarce_days_fixture()
    free_group = requirement("lliure", "Alfred", "G1")
    only_friday = requirement("nomes-divendres", "Alfred", "Tarda")
    other_teacher = requirement("altre-professor", "Berta", "G1")
    # El grup "Tarda" només és disponible el divendres (dies 0-3 bloquejats).
    blocked_activities = blocked(group_id="Tarda", days=(0, 1, 2, 3))

    ordered = use_cases._order_requirements_by_scarce_days(
        [free_group, other_teacher, only_friday], blocked_activities, {"alfred"}
    )

    assert [item.id for item in ordered] == ["nomes-divendres", "lliure", "altre-professor"]


def test_scarce_days_ordering_is_noop_without_max_days_teachers_and_respects_priority() -> None:
    use_cases, requirement, blocked = _scarce_days_fixture()
    first = requirement("primer", "Alfred", "G1", priority=2)
    scarce = requirement("escas", "Alfred", "Tarda", priority=2)
    urgent = requirement("urgent", "Berta", "G1", priority=1)
    blocked_activities = blocked(group_id="Tarda", days=(0, 1, 2, 3))

    assert use_cases._order_requirements_by_scarce_days([first, scarce], blocked_activities, set()) == [first, scarce]
    ordered = use_cases._order_requirements_by_scarce_days(
        [first, scarce, urgent], blocked_activities, {"alfred"}
    )
    assert [item.id for item in ordered] == ["urgent", "escas", "primer"]


def test_joint_group_classes_are_placed_before_single_group_ones_within_the_same_priority() -> None:
    use_cases, requirement, _ = _scarce_days_fixture()
    single = requirement("un-grup", "Ana", "GI", priority=2)
    joint = requirement("conjunta", "Berta", "GI, GP", priority=2)
    urgent = requirement("urgent", "Carla", "GP", priority=1)

    ordered = use_cases._order_requirements_by_scarce_days([single, joint, urgent], [], set())

    assert [item.id for item in ordered] == ["urgent", "conjunta", "un-grup"]
    # Sense classes conjuntes l'ordre original no canvia.
    assert use_cases._order_requirements_by_scarce_days([single, urgent], [], set()) == [urgent, single]

