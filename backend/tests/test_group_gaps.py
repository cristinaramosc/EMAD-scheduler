"""Cap grup pot tenir un forat de 2 o més franges (30 min) en un dia.
Les franges no disponibles del grup (p. ex. el dinar) no compten com a forat."""

import pytest

from backend.application.scheduler_use_cases import SchedulerUseCases
from backend.scheduler_engine.models import Activity, GenerationContext, SchoolCalendar
from backend.scheduler_engine.solver_repair import solve_requirements
from backend.tests.test_solver_repair import _blocked_teacher, _requirement

HOURS = [f"{8 + index // 2}:{'30' if index % 2 else '00'}" for index in range(24)]


def _context(day_name: str, blocked):
    return GenerationContext(
        school_calendar=SchoolCalendar(days=[0], periods_per_day=12),
        existing_scheduled_activities=tuple(blocked),
        configuration={"day_names": [day_name], "hour_names": HOURS[:12]},
    )


def _forced(first_start: int, second_start: int):
    """Dues classes d'1 h del mateix grup, cadascuna només possible a una franja."""
    blocked = [
        _blocked_teacher("Marta", first_start + 2, 11),
        _blocked_teacher("Pau", 0, second_start - 1),
        _blocked_teacher("Pau", second_start + 2, 11),
    ]
    if first_start > 0:
        blocked.append(_blocked_teacher("Marta", 0, first_start - 1))
    return blocked


def _requirements(group: str):
    return [
        _requirement("a", group, "Marta", hours=1.0),
        _requirement("b", group, "Pau", hours=1.0),
    ]


def test_the_solver_rejects_a_two_slot_hole_in_any_group():
    pytest.importorskip("ortools")
    # 1a classe a les 8:00-9:00 i 2a a les 10:00-11:00: forat de 2 franges
    placements = solve_requirements(
        _requirements("1r APGI"), _context("Dimecres", _forced(0, 4)), time_limit_s=10
    )

    assert placements is None


def test_the_solver_accepts_a_one_slot_hole():
    pytest.importorskip("ortools")
    # 8:00-9:00 i 9:30-10:30: queda una sola franja buida
    placements = solve_requirements(
        _requirements("1r APGI"), _context("Dimecres", _forced(0, 3)), time_limit_s=10
    )

    assert placements is not None and len(placements) == 2


def _group_unavailable(group: str, first_period: int, last_period: int):
    blocked = _blocked_teacher("x", first_period, last_period)
    blocked.group_id = group
    return blocked


def test_unavailable_slots_between_classes_are_not_a_gap():
    pytest.importorskip("ortools")
    # Classes a les 8:00 i a les 10:00; les franges 1-3 són no disponibles
    # del grup (dinar): no hi ha cap forat, sigui quin sigui el grup o el dia.
    blocked = _forced(0, 4) + [_group_unavailable("1r COM", 2, 3)]
    placements = solve_requirements(_requirements("1r COM"), _context("Dimecres", blocked), time_limit_s=10)

    assert placements is not None and len(placements) == 2


def test_1r_com_on_other_days_has_no_lunch_exception():
    pytest.importorskip("ortools")
    placements = solve_requirements(
        _requirements("1r COM"), _context("Dijous", _forced(0, 4)), time_limit_s=10
    )

    assert placements is None


def _activity(identifier, group, day, start, duration):
    return Activity(
        id=identifier, teacher="X", subject=f"S{identifier}", group=group, room="A",
        day=day, start=start, duration=duration,
    )


def _use_cases():
    use_cases = SchedulerUseCases.__new__(SchedulerUseCases)
    use_cases._time_labels = {"day_names": ["Dilluns", "Dimecres"], "hour_names": HOURS}
    return use_cases


def test_group_gap_violations_counts_holes_of_two_or_more_slots():
    use_cases = _use_cases()

    assert use_cases._group_gap_violations([_activity(1, "G", "Dilluns", "8:00", 2), _activity(2, "G", "Dilluns", "10:00", 2)]) == 1
    assert use_cases._group_gap_violations([_activity(1, "G", "Dilluns", "8:00", 2), _activity(2, "G", "Dilluns", "9:30", 2)]) == 0
    assert use_cases._group_gap_violations([_activity(1, "G", "Dilluns", "8:00", 2), _activity(2, "G", "Dilluns", "9:00", 2)]) == 0


def test_group_gap_violations_ignores_the_1r_com_wednesday_lunch_and_counts_shared_groups():
    use_cases = _use_cases()
    lunch = [_activity(1, "1r COM", "Dimecres", "8:00", 2), _activity(2, "1r COM", "Dimecres", "14:00", 2)]
    shared = [_activity(1, "GI, GP", "Dilluns", "8:00", 2), _activity(2, "GP", "Dilluns", "10:00", 2)]

    assert use_cases._group_gap_violations(lunch) == 0
    assert use_cases._group_gap_violations(shared) == 1  # GP té el forat; GI no


def test_a_pfi_day_with_three_hours_in_a_row_gets_a_missing_break_warning():
    use_cases = _use_cases()
    no_break = [_activity(1, "PFI", "Dilluns", "8:00", 4), _activity(2, "PFI", "Dilluns", "10:00", 4)]
    with_break = [_activity(1, "PFI", "Dilluns", "8:00", 4), _activity(2, "PFI", "Dilluns", "10:30", 4)]
    short_day = [_activity(1, "PFI", "Dilluns", "8:00", 4)]
    other_group = [_activity(1, "GP", "Dilluns", "8:00", 4), _activity(2, "GP", "Dilluns", "10:00", 4)]

    assert use_cases._missing_break_warnings(no_break) == ["PFI Dilluns: sense descans (hi ha 4 h de classe seguides)."]
    assert use_cases._missing_break_warnings(with_break) == []
    assert use_cases._missing_break_warnings(short_day) == []
    assert use_cases._missing_break_warnings(other_group) == []  # només PFI ha de tenir descans


def _pfi_monday(other=None):
    activities = [
        Activity(id=1, teacher="Judit", subject="PFI Tutoria", group="PFI", room="A", day="Dilluns", start="8:30", duration=2, fixed=True),
        Activity(id=2, teacher="Imma", subject="MFG1", group="PFI", room="B", day="Dilluns", start="9:30", duration=4),
        Activity(id=3, teacher="Joan Carles, Judit", subject="PFI Taller", group="PFI", room="Taller", day="Dilluns", start="11:30", duration=6, fixed=True),
    ]
    return activities + ([other] if other else [])


def _breaks_use_cases():
    use_cases = _use_cases()
    use_cases._academic_data_repo = None
    use_cases._time_labels = {"day_names": ["Dilluns"], "hour_names": HOURS}
    return use_cases


def test_the_default_pfi_break_can_shift_a_fixed_class_by_half_an_hour():
    activities = _pfi_monday()

    _breaks_use_cases()._insert_default_group_breaks(activities)

    starts = {activity.id: activity.start for activity in activities}
    # 6 h seguides: el pati s'obre cap al mig (forat d'11:30 a 12:00) i el Taller fix baixa 30 min
    assert starts == {1: "8:30", 2: "9:30", 3: "12:00"}


def test_the_default_pfi_break_advances_earlier_classes_when_shifting_later_ones_would_conflict():
    other = Activity(id=4, teacher="Judit", subject="Altres", group="GP", room="C", day="Dilluns", start="14:30", duration=2)
    activities = _pfi_monday(other)

    _breaks_use_cases()._insert_default_group_breaks(activities)

    # Desplaçar el Taller xocaria amb Judit; el pati s'obre avançant 30 min la classe d'abans.
    assert {activity.id: activity.start for activity in activities} == {1: "8:00", 2: "9:00", 3: "11:30", 4: "14:30"}


def test_the_validation_configuration_is_computed_once_per_generation():
    use_cases = _use_cases()
    calls = []
    use_cases._compute_configuration = lambda: calls.append(1) or {"day_names": ["Dilluns"]}

    with use_cases._frozen_configuration():
        first = use_cases._build_configuration()
        first["day_names"] = ["mutat"]  # una còpia: no pot afectar la següent crida
        second = use_cases._build_configuration()
    third = use_cases._build_configuration()  # fora de la generació es torna a calcular

    assert second == {"day_names": ["Dilluns"]}
    assert len(calls) == 2 and third == {"day_names": ["Dilluns"]}
