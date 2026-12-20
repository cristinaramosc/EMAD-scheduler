"""`_reduce_teacher_gaps`: les classes soltes d'un professor s'enganxen a les seves
altres activitats sense crear conflictes ni repetir l'assignatura el mateix dia."""

from application.scheduler_use_cases import SchedulerUseCases
from repositories.academic_data_repository import AcademicDataRepository
from repositories.requirement_repository import RequirementRepository
from scheduler_engine.engine import SchedulerEngine
from scheduler_engine.models import Activity, SchoolCalendar

_HOURS = [f"{8 + i // 2}:{'00' if i % 2 == 0 else '30'}" for i in range(28)]
_DAYS = ["Dilluns", "Dimarts", "Dimecres", "Dijous", "Divendres"]


def _use_cases() -> SchedulerUseCases:
    repo = AcademicDataRepository()
    repo.create_group({"name": "GI"})
    repo.create_teacher({"name": "Bego"})
    repo.create_teacher({"name": "Sònia"})
    return SchedulerUseCases(
        requirement_repo=RequirementRepository(),
        scheduler_engine=SchedulerEngine(),
        proposal_store={},
        school_calendar=SchoolCalendar(days=list(range(5)), periods_per_day=len(_HOURS)),
        academic_data_repo=repo,
        time_labels={"day_names": _DAYS, "hour_names": _HOURS},
    )


def _act(id_, teacher, subject, group, day, start, duration):
    return Activity(id=id_, teacher=teacher, subject=subject, group=group, room="", day=day, start=start, duration=duration)


def test_last_hour_class_moves_to_start_of_group_day():
    uc = _use_cases()
    activities = [
        _act(1, "Bego", "Multimèdia", "GI", "Dimarts", "12:30", 5),
        _act(2, "Sònia", "Interfícies", "GI", "Dimarts", "16:30", 3),
        _act(3, "Bego", "GPP", "GI", "Dimarts", "20:00", 3),
    ]
    uc._reduce_teacher_gaps(activities, [])
    gpp = next(a for a in activities if a.subject == "GPP")
    assert (gpp.day, gpp.start) == ("Dimarts", "15:00")


def test_does_not_repeat_same_subject_on_the_same_day():
    uc = _use_cases()
    activities = [
        _act(1, "Bego", "Multimèdia", "GI", "Dimarts", "12:30", 5),
        _act(2, "Bego", "GPP", "GI", "Dimarts", "20:00", 3),
        _act(3, "Bego", "Obra", "GI", "Dijous", "10:00", 2),
        _act(4, "Bego", "GPP", "GI", "Dijous", "18:00", 2),
    ]
    uc._reduce_teacher_gaps(activities, [])
    gpp_days = [a.day for a in activities if a.subject == "GPP"]
    assert sorted(gpp_days) == ["Dijous", "Dimarts"]


def test_fixed_activities_are_never_moved():
    uc = _use_cases()
    fixed = _act(3, "Bego", "GPP", "GI", "Dimarts", "20:00", 3)
    fixed.fixed = True
    activities = [_act(1, "Bego", "Multimèdia", "GI", "Dimarts", "12:30", 5), fixed]
    uc._reduce_teacher_gaps(activities, [])
    assert fixed.start == "20:00"
