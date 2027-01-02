"""Una assignació amb "Durades de sessió permeses" de 2+ sessions (p.ex. 2+1)
pot tenir les sessions el mateix dia; les altres assignatures no."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from application.scheduler_use_cases import SchedulerUseCases
from scheduler_engine.engine import SchedulerEngine
from scheduler_engine.models import Activity, Schedule
from services.ortools_optimizer import OptimizerError, optimize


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


def test_optimizer_allows_declared_split_sessions_on_the_only_available_day():
    rules = json.loads(
        (Path(__file__).resolve().parents[1] / "data" / "regles_horari.json").read_text()
    )
    hour_names = [f"{8 + i // 2}:{(i % 2) * 30:02d}" for i in range(28)]
    blocked_teacher_slots = {
        (day, period)
        for day in range(1, 5)
        for period in range(len(hour_names))
    }
    config = {
        "day_names": ["Dilluns", "Dimarts", "Dimecres", "Dijous", "Divendres"],
        "hour_names": hour_names,
        "blocked_slots": {("teacher", "Josep"): blocked_teacher_slots},
        "group_time_window_constraints": {},
        "group_max_days_constraints": {},
        "group_min_daily_hours_constraints": {},
        "teacher_max_attendance_days_constraints": {},
        "teacher_max_days_constraints": {},
        "consecutive_pairs": [],
        "same_day_split": [("Fonaments DG", "1r APGI", "Josep")],
    }
    activities = [
        {
            "id": 1,
            "teacher": "Josep",
            "subject": "Fonaments DG",
            "group": "1r APGI",
            "room": "",
            "day": "Dilluns",
            "start": "8:00",
            "duration": 3,
            "fixed": False,
        },
        {
            "id": 2,
            "teacher": "Josep",
            "subject": "Fonaments DG",
            "group": "1r APGI",
            "room": "",
            "day": "Dilluns",
            "start": "9:30",
            "duration": 3,
            "fixed": False,
        },
    ]
    activities.extend(
        {
            "id": index,
            "teacher": f"Professor {index}",
            "subject": f"Assignatura {index}",
            "group": f"Grup {index}",
            "room": "",
            "day": "Dilluns",
            "start": "8:00",
            "duration": 4,
            "fixed": False,
        }
        for index in range(3, 7)
    )

    optimized, _ = optimize(
        activities,
        config,
        rules,
        FIX=[],
        PREF=[],
        locked={"1r APGI", *(f"Grup {index}" for index in range(3, 7))},
        seconds=4,
        progress=lambda *_: None,
        stop=lambda: False,
    )

    fonaments_sessions = [activity for activity in optimized if activity.subject == "Fonaments DG"]
    assert len(fonaments_sessions) == 2
    assert {activity.day for activity in fonaments_sessions} == {"Dilluns"}

    with pytest.raises(OptimizerError, match="INFEASIBLE"):
        optimize(
            activities,
            {**config, "same_day_split": []},
            rules,
            FIX=[],
            PREF=[],
            locked={"1r APGI", *(f"Grup {index}" for index in range(3, 7))},
            seconds=4,
            progress=lambda *_: None,
            stop=lambda: False,
        )


def test_optimizer_keeps_relaxed_teacher_day_limits_as_soft_constraints():
    rules = json.loads(
        (Path(__file__).resolve().parents[1] / "data" / "regles_horari.json").read_text()
    )
    for key in (
        "partida_obligatoria",
        "bloquejos_extra",
        "dia_fix",
        "sense_hores_centre_parcials",
        "grups_pati",
        "grups_cada_dia",
        "pati_despres_segona",
        "pati_cada_dia",
        "consecutives_obligatories",
        "parelles_quadrimestre",
        "ultima_hora",
        "dia_preferit_ignorat",
    ):
        rules[key] = []
    rules["coordinacio_per_quadrimestre"] = []
    rules["hores_centre_fins"] = {}
    rules["minim_reduit"] = {}

    hour_names = [f"{8 + i // 2}:{(i % 2) * 30:02d}" for i in range(28)]
    config = {
        "day_names": ["Dilluns", "Dimarts", "Dimecres", "Dijous", "Divendres"],
        "hour_names": hour_names,
        "blocked_slots": {},
        "group_time_window_constraints": {},
        "group_max_days_constraints": {},
        "group_min_daily_hours_constraints": {},
        "teacher_max_attendance_days_constraints": {"t": 1},
        "teacher_max_days_constraints": {"t": 1},
        "consecutive_pairs": [],
        "same_day_split": [],
    }
    activities = [
        {
            "id": 1,
            "teacher": "T",
            "subject": "Subject A",
            "group": "GA",
            "room": "",
            "day": "Dilluns",
            "start": "8:00",
            "duration": 4,
            "fixed": False,
        },
        {
            "id": 2,
            "teacher": "T",
            "subject": "Subject B",
            "group": "GB",
            "room": "",
            "day": "Dimarts",
            "start": "8:00",
            "duration": 4,
            "fixed": False,
        },
    ]
    activities.extend(
        {
            "id": index,
            "teacher": f"Professor {index}",
            "subject": f"Assignatura {index}",
            "group": f"Grup {index}",
            "room": "",
            "day": "Dilluns",
            "start": "8:00",
            "duration": 4,
            "fixed": False,
        }
        for index in range(3, 7)
    )

    optimized, _ = optimize(
        activities,
        config,
        rules,
        FIX=[],
        PREF=[],
        locked={"GA", "GB", *(f"Grup {index}" for index in range(3, 7))},
        seconds=4,
        progress=lambda *_: None,
        stop=lambda: False,
    )

    teacher_days = {activity.day for activity in optimized if activity.teacher == "T"}
    assert teacher_days == {"Dilluns", "Dimarts"}


def test_optimizer_can_relax_a_fixed_slot_and_reports_the_change():
    rules = json.loads(
        (Path(__file__).resolve().parents[1] / "data" / "regles_horari.json").read_text()
    )
    for key in (
        "partida_obligatoria",
        "bloquejos_extra",
        "dia_fix",
        "sense_hores_centre_parcials",
        "grups_pati",
        "grups_cada_dia",
        "pati_despres_segona",
        "pati_cada_dia",
        "consecutives_obligatories",
        "parelles_quadrimestre",
        "ultima_hora",
        "dia_preferit_ignorat",
    ):
        rules[key] = []
    rules["coordinacio_per_quadrimestre"] = []
    rules["hores_centre_fins"] = {}
    rules["minim_reduit"] = {}

    hour_names = [f"{8 + i // 2}:{(i % 2) * 30:02d}" for i in range(28)]
    config = {
        "day_names": ["Dilluns", "Dimarts", "Dimecres", "Dijous", "Divendres"],
        "hour_names": hour_names,
        "blocked_slots": {},
        "group_time_window_constraints": {},
        "group_max_days_constraints": {},
        "group_min_daily_hours_constraints": {},
        "teacher_max_attendance_days_constraints": {},
        "teacher_max_days_constraints": {},
        "consecutive_pairs": [],
        "same_day_split": [],
    }
    activities = [
        {
            "id": index,
            "teacher": "T" if index in (1, 2) else f"Professor {index}",
            "subject": f"Assignatura {index}",
            "group": f"Grup {index}",
            "room": "",
            "day": "Dilluns",
            "start": "8:00",
            "duration": 4,
            "fixed": False,
        }
        for index in range(1, 7)
    ]

    optimized, notes = optimize(
        activities,
        config,
        rules,
        FIX=[
            ("Assignatura 1", "Grup 1", "T", "Dilluns", "8:00"),
            ("Assignatura 2", "Grup 2", "T", "Dilluns", "8:00"),
        ],
        PREF=[],
        locked={f"Grup {index}" for index in range(3, 7)},
        seconds=4,
        progress=lambda *_: None,
        stop=lambda: False,
        relax_fixes=True,
    )

    moved = [
        activity for activity in optimized
        if activity.subject in {"Assignatura 1", "Assignatura 2"}
        and (activity.day, activity.start) != ("Dilluns", "8:00")
    ]
    assert len(moved) == 1
    assert len(notes) == 1
    assert notes[0].startswith(f"Fix flexibilitzat: {moved[0].subject}")

    with pytest.raises(OptimizerError, match="INFEASIBLE"):
        optimize(
            activities,
            config,
            rules,
            FIX=[
                ("Assignatura 1", "Grup 1", "T", "Dilluns", "8:00"),
                ("Assignatura 2", "Grup 2", "T", "Dilluns", "8:00"),
            ],
            PREF=[],
            locked={f"Grup {index}" for index in range(3, 7)},
            seconds=4,
            progress=lambda *_: None,
            stop=lambda: False,
        )
