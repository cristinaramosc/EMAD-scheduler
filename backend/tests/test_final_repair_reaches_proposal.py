"""Els darrers passos de `generate_proposals_from_academic_data` (alineació 1Q/2Q,
repàs d'extrems de les compartides GI/GP i recompte final de conflictes) s'han
d'aplicar a les propostes que es retornen.

Cas real: `_apply_quarter_pair_alignment` retorna un `ScheduleProposal` nou
quan hi ha parelles 1Q/2Q; si el resultat dels passos posteriors es desa només a
aquesta còpia, la proposta retornada conserva les activitats i els conflictes
d'abans (p. ex. l'avís "1r COM només té 2 h de classe dijous (mínim 3 h)" quan
en realitat en té 4)."""

from application.scheduler_use_cases import SchedulerUseCases
from repositories.academic_data_repository import AcademicDataRepository
from repositories.requirement_repository import RequirementRepository
from scheduler_engine.engine import SchedulerEngine
from scheduler_engine.models import Activity, SchoolCalendar

_DAY_NAMES = ["Dilluns", "Dimarts", "Dimecres", "Dijous", "Divendres"]
_HOUR_NAMES = [f"{8 + index // 2}:{'00' if index % 2 == 0 else '30'}" for index in range(28)]


def _use_cases_with_a_quarter_pair() -> SchedulerUseCases:
    repo = AcademicDataRepository()
    repo.create_group({"name": "1r APGI"})
    repo.create_group({"name": "1r COM"})
    repo.create_teacher({"name": "Ana"})
    repo.create_teacher({"name": "Bo"})
    repo.create_canonical_assignment(
        {"teacher": "Ana", "subject": "Foto 1Q", "group": "1r APGI", "weekly_hours": 2}
    )
    repo.create_canonical_assignment(
        {"teacher": "Bo", "subject": "Anglès 2Q", "group": "1r APGI", "weekly_hours": 2}
    )
    repo.create_canonical_assignment(
        {"teacher": "Ana", "subject": "Dibuix", "group": "1r COM", "weekly_hours": 2}
    )
    return SchedulerUseCases(
        requirement_repo=RequirementRepository(),
        scheduler_engine=SchedulerEngine(),
        proposal_store={},
        school_calendar=SchoolCalendar(days=list(range(5)), periods_per_day=len(_HOUR_NAMES)),
        time_labels={"day_names": _DAY_NAMES, "hour_names": _HOUR_NAMES},
        academic_data_repo=repo,
    )


def _copy(activity, **changes):
    values = dict(
        id=activity.id,
        teacher=activity.teacher,
        subject=activity.subject,
        group=activity.group,
        room=activity.room,
        day=activity.day,
        start=activity.start,
        duration=activity.duration,
        fixed=activity.fixed,
    )
    values.update(changes)
    return Activity(**values)


def test_the_final_shared_edge_repair_result_is_what_the_proposal_returns(monkeypatch):
    def marker_repair(self, activities, generator, context):
        return [_copy(activity, room="REPAIRED") for activity in activities]

    monkeypatch.setattr(SchedulerUseCases, "_repair_shared_gi_gp_day_edges", marker_repair)
    use_cases = _use_cases_with_a_quarter_pair()

    result = use_cases.generate_proposals_from_academic_data()
    activities = result["best_proposal"]["activities"]

    assert activities
    assert {activity["room"] for activity in activities} == {"REPAIRED"}


def test_the_final_conflicts_are_recomputed_after_the_last_repair(monkeypatch):
    def clashing_repair(self, activities, generator, context):
        # Deixa dues classes de la mateixa professora a la mateixa franja.
        first = next(a for a in activities if a.teacher == "Ana" and a.subject == "Foto 1Q")
        return [
            _copy(a, day=first.day, start=first.start)
            if a.teacher == "Ana" and a.subject == "Dibuix"
            else a
            for a in activities
        ]

    monkeypatch.setattr(SchedulerUseCases, "_repair_shared_gi_gp_day_edges", clashing_repair)
    use_cases = _use_cases_with_a_quarter_pair()

    result = use_cases.generate_proposals_from_academic_data()
    conflicts = result["best_proposal"]["conflicts"]

    assert any(conflict["type"] == "teacher_conflict" for conflict in conflicts), conflicts
