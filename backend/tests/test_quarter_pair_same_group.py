"""Parelles 1Q/2Q del mateix grup amb professors diferents.

Cas real: una 2Q compartida GI+GP (Sònia) ha d'anar a la mateixa franja que la
1Q de GI (Sònia) i també que la 1Q de GP (Cristina), encara que a GP el
professor sigui un altre."""

import pytest

from backend.application.scheduler_use_cases import SchedulerUseCases
from backend.models.teaching_block import TeachingBlock
from backend.models.teaching_requirement import TeachingRequirement
from backend.scheduler_engine.models import (
    Activity,
    GenerationContext,
    SchoolCalendar,
    ScheduledActivity,
    TimeSlot,
)
from backend.scheduler_engine.quarter_utils import quarter_pair_indexes
from backend.scheduler_engine.solver_repair import _preference_pairs, solve_requirements


def _items():
    return [
        ("GI", "Projectes UF4 1Q", ["Sònia"], 4),  # 0
        ("GI, GP", "Ll. disp. 2Q", ["Sònia"], 4),  # 1
        ("GP", "Projectes UF4 1Q", ["Cristina"], 4),  # 2
        ("GI, GP", "Audio UF3 2Q", ["Bego"], 6),  # 3
        ("GI", "Audio UF3 1Q", ["Bego"], 8),  # 4
    ]


def test_the_shared_2q_pairs_with_the_1q_of_each_group_even_with_another_teacher():
    pairs = set(quarter_pair_indexes(_items()))

    assert (0, 1) in pairs  # mateix professor (GI)
    assert (3, 4) in pairs  # mateix professor (GI)
    assert (1, 2) in pairs  # la 1Q de GP, d'igual durada, amb la 2Q compartida
    assert (2, 3) not in pairs  # no amb la 2Q de durada diferent
    assert len(pairs) == 3


def test_a_1q_without_a_partner_takes_the_2q_of_equal_duration():
    items = [
        ("GP", "A 1Q", ["X"], 4),
        ("GP", "B 2Q", ["Y"], 6),
        ("GP", "C 2Q", ["Z"], 4),
    ]
    assert quarter_pair_indexes(items) == [(0, 2)]


def test_two_1q_of_the_same_group_never_share_one_2q():
    items = [
        ("G", "A 1Q", ["X"], 4),
        ("G", "B 1Q", ["Y"], 4),
        ("G", "C 2Q", ["X"], 4),
    ]
    assert quarter_pair_indexes(items) == [(0, 2)]


def test_items_without_a_fixed_duration_are_ignored():
    items = [("G", "A 1Q", ["X"], None), ("G", "B 2Q", ["Y"], 4)]
    assert quarter_pair_indexes(items) == []


def test_post_alignment_matching_uses_the_same_criterion():
    def activity(identifier, subject, teacher, duration):
        return Activity(
            id=identifier, teacher=teacher, subject=subject, group="GP",
            room="A", day="Divendres", start="15:00", duration=duration,
        )

    one = activity(1, "Projectes 1Q", "Cristina", 4)
    long_two = activity(2, "Audio 2Q", "Bego", 6)
    equal_two = activity(3, "Ll. disp. 2Q", "Sònia", 4)

    pairs = SchedulerUseCases._match_quarter_pairs(None, [one], [long_two, equal_two])

    assert pairs == [(one, equal_two)]


def _requirement(req_id, group, subject, teacher):
    return TeachingRequirement(
        id=req_id, group_id=group, subject_id=subject, teacher_id=teacher,
        weekly_hours=2.0, min_days=1, max_days=1, min_block_duration=0.5,
        max_consecutive_hours=2.0, allow_half_hour_blocks=False, preferred_rooms=[],
    )


def _unavailable(teacher, first_period, last_period):
    metadata = {"synthetic": True, "constraint": "teacher_not_available"}
    return ScheduledActivity(
        teaching_block=TeachingBlock(
            id=f"blocked-{teacher}", duration=0.5, order=0, duration_blocks=1, metadata=metadata
        ),
        day=0,
        start_timeslot=TimeSlot(day=0, period=first_period),
        duration=last_period - first_period + 1,
        teacher_id=teacher,
        group_id="",
        metadata=metadata,
    )


def _shared_requirements():
    return [
        _requirement("gi1q", "GI", "Projectes 1Q", "Sònia"),
        _requirement("shared2q", "GI, GP", "Ll. disp. 2Q", "Sònia"),
        _requirement("gp1q", "GP", "Projectes 1Q", "Cristina"),
    ]


def test_the_solver_models_the_pair_between_different_teachers():
    pytest.importorskip("ortools")
    _consecutive, quarter = _preference_pairs(_shared_requirements(), [])

    assert {(a, b) for a, b, _x, _y in quarter} == {(0, 1), (1, 2)}


def test_the_solver_aligns_the_shared_2q_with_the_1q_of_both_groups():
    pytest.importorskip("ortools")
    # La Cristina no pot fins la franja 2: sense el parellatge ampliat, la seva
    # 1Q quedaria desalineada i les altres dues començarien a la franja 0.
    context = GenerationContext(
        school_calendar=SchoolCalendar(days=[0], periods_per_day=12),
        existing_scheduled_activities=(_unavailable("Cristina", 0, 1),),
        configuration={},
    )

    placements = solve_requirements(_shared_requirements(), context, time_limit_s=15)

    assert placements is not None
    starts = {index: (day, start) for index, _order, _duration, day, start in placements}
    assert starts[0] == starts[1] == starts[2]
