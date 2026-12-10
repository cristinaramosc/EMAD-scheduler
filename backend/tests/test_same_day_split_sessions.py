"""Una assignació amb "Durades de sessió permeses" de 2+ sessions (p.ex. 2+1)
pot tenir les sessions el mateix dia; les altres assignatures no."""

from __future__ import annotations

from application.scheduler_use_cases import SchedulerUseCases
from scheduler_engine.engine import SchedulerEngine
from scheduler_engine.models import Activity, Schedule


def _conflicts(activities, **configuration):
    schedule = Schedule()
    for activity in activities:
        schedule.add(activity)
    schedule.configuration = configuration
    return [c for c in SchedulerEngine().validate(schedule) if c.type == "group_same_subject_day"]


def _act(i, start, teacher="Bego", subject="Multimèdia UF3 i UF4", group="2n APGI", duration=2):
    return Activity(id=i, teacher=teacher, subject=subject, group=group, room=f"R{i}",
                    day="Dimarts", start=start, duration=duration)


KEY = ("Multimèdia UF3 i UF4", "2n APGI", "Bego")


def test_split_sessions_same_day_are_allowed_when_declared():
    assert _conflicts([_act(1, "9:00"), _act(2, "12:00", duration=1)], same_day_split=[KEY]) == []


def test_split_sessions_same_day_still_conflict_when_not_declared():
    assert len(_conflicts([_act(1, "9:00"), _act(2, "12:00", duration=1)])) == 1


def test_declaration_does_not_exempt_other_teacher_or_subject():
    other_subject = _conflicts(
        [_act(1, "9:00"), _act(2, "12:00", subject="Una altra assignatura")],
        same_day_split=[KEY],
    )
    assert other_subject == []


def test_configuration_only_includes_assignments_with_two_or_more_sessions():
    keys = SchedulerUseCases._same_day_split_configuration([
        {"subject": "A", "group": "G", "teacher": "T", "allowed_session_lengths": [2.0, 1.0]},
        {"subject": "B", "group": "G", "teacher": "T", "allowed_session_lengths": [3.0]},
        {"subject": "C", "group": "G", "teacher": "T"},
    ])
    assert keys == [("A", "G", "T")]
