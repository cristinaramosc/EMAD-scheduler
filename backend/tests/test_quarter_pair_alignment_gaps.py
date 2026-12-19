"""L'alineació d'una parella 1Q/2Q no pot deixar un forat al grup.

Cas real (divendres de 2n APGI): Mitjans informàtics 1Q a les 11:30 i Packaging
2Q a les 13:00, amb classes seguides abans. La via de reserva de l'alineació
movia la classe que comença abans cap a les 13:00 sense mirar els forats i
deixava 2 h buides (11:00-13:00). Ara, si l'hora més tardana crea un forat, la
parella s'alinea a l'hora de la que comença abans."""

from application.scheduler_use_cases import SchedulerUseCases
from repositories.academic_data_repository import AcademicDataRepository
from repositories.requirement_repository import RequirementRepository
from scheduler_engine.engine import SchedulerEngine
from scheduler_engine.models import Activity, ScheduleProposal, SchoolCalendar

_HOURS = [f"{8 + index // 2}:{'00' if index % 2 == 0 else '30'}" for index in range(16)]


def _use_cases() -> SchedulerUseCases:
    use_cases = SchedulerUseCases(
        requirement_repo=RequirementRepository(),
        scheduler_engine=SchedulerEngine(),
        proposal_store={},
        school_calendar=SchoolCalendar(days=[0], periods_per_day=len(_HOURS)),
        time_labels={"day_names": ["Divendres"], "hour_names": _HOURS},
        academic_data_repo=AcademicDataRepository(),
    )
    return use_cases


def _friday(first_quarter_start: str, second_quarter_start: str):
    return [
        Activity(1, "Bego", "Multimèdia", "2n APGI", "", "Divendres", "8:00", 3),
        Activity(2, "Alfred", "GPP", "2n APGI", "", "Divendres", "9:30", 3),
        Activity(3, "Alfred", "Mitjans informàtics 1Q", "2n APGI", "", "Divendres", first_quarter_start, 4),
        Activity(4, "Eva", "Packaging 2Q", "2n APGI", "", "Divendres", second_quarter_start, 4),
    ]


def test_pair_alignment_does_not_leave_a_two_hour_gap_in_the_group():
    use_cases = _use_cases()
    activities = _friday("11:30", "13:00")
    proposal = ScheduleProposal(id="friday", activities=activities, score=0, conflicts=[], warnings=[])

    aligned = use_cases._apply_quarter_pair_alignment(proposal)
    by_subject = {activity.subject: activity for activity in aligned.activities}

    # Les dues classes comparteixen franja...
    assert by_subject["Mitjans informàtics 1Q"].start == by_subject["Packaging 2Q"].start
    # ...sense deixar més que el descans d'una franja que ja hi havia.
    assert use_cases._group_gap_slots(aligned.activities, {"2n apgi"}, {"Divendres"}) <= 1
