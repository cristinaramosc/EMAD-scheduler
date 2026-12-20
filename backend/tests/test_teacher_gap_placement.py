"""`_teacher_gap_penalty`: el generador prefereix franges que no deixen forats al professor."""

from backend.models.teaching_block import TeachingBlock
from backend.scheduler_engine.models.generation_context import GenerationContext
from backend.scheduler_engine.models.scheduled_activity import ScheduledActivity
from backend.scheduler_engine.models.school_calendar import SchoolCalendar
from backend.scheduler_engine.models.timeslot import TimeSlot
from backend.scheduler_engine.placement_strategy import GreedyPlacementStrategy

_HOURS = [f"{8 + i // 2}:{'00' if i % 2 == 0 else '30'}" for i in range(28)]


def _block(duration_blocks=2):
    return TeachingBlock(
        id="b", duration=duration_blocks / 2, order=1, duration_blocks=duration_blocks,
        preferred_room_id=None, preferred_teacher_id="Bego",
        metadata={"teacher": "Bego", "group": "GI"},
    )


def _existing(period, duration):
    return ScheduledActivity(
        teaching_block=_block(duration), day=1, start_timeslot=TimeSlot(day=1, period=period),
        duration=duration, teacher_id="Bego", group_id="GI",
    )


def _context():
    return GenerationContext(
        school_calendar=SchoolCalendar(days=list(range(5)), periods_per_day=len(_HOURS)),
        existing_scheduled_activities=(), fixed_activities=(), blocked_time_slots=(),
        configuration={"hour_names": _HOURS},
    )


def test_touching_the_teachers_other_class_costs_nothing_and_a_far_slot_creates_a_gap():
    strategy = GreedyPlacementStrategy()
    existing = [_existing(period=14, duration=5)]  # 15:00-17:30
    near = strategy._teacher_gap_penalty(_block(3), 1, TimeSlot(day=1, period=19), existing, _context())
    far = strategy._teacher_gap_penalty(_block(3), 1, TimeSlot(day=1, period=24), existing, _context())
    assert near == 0
    assert far > 0


def test_filling_an_existing_gap_is_preferred():
    strategy = GreedyPlacementStrategy()
    existing = [_existing(14, 2), _existing(21, 2)]  # 15:00-16:00 i 18:30-19:30
    fill = strategy._teacher_gap_penalty(_block(5), 1, TimeSlot(day=1, period=16), existing, _context())
    assert fill < 0
