import sys
from types import ModuleType

from services import optimize_job
from scheduler_engine.models import Activity, ScheduleProposal


def test_run_publishes_initial_proposal_before_optimizer(monkeypatch):
    initial = {
        "best_proposal": {"id": "initial", "activities": []},
        "proposals": [{"id": "initial", "activities": []}],
        "unscheduled_activities": [],
        "statistics": {"optimizer": "greedy"},
    }

    class FakeUseCases:
        def generate_proposals(self, requirement_ids):
            assert requirement_ids == []
            return initial

    optimize_job._JOB.clear()
    optimize_job._JOB.update(state="running", progress=0.0, message="", result=None)

    def observe_initial(use_cases, result):
        status = optimize_job.status()
        assert status["result"] is initial
        assert status["progress"] == 0.15
        assert status["message"] == "Proposta inicial disponible · optimitzant"
        return result

    monkeypatch.setattr(optimize_job, "_optimize", observe_initial)

    optimize_job._run(FakeUseCases())

    assert optimize_job.status()["state"] == "done"


def test_optimizer_reapplies_schedule_repairs_and_keeps_coordination_warnings(monkeypatch):
    fol = Activity(1, "A", "FOL UF3", "GP", "", "Dilluns", "8:00", 2)
    gpp = Activity(2, "B", "GPP", "GP", "", "Dimarts", "8:00", 2)
    base = ScheduleProposal(
        id="initial",
        activities=[fol, gpp],
        warnings=["Reunió de coordinació «Direcció» no planificada."],
    )

    class Repository:
        @staticmethod
        def active_canonical_assignments():
            return []

        @staticmethod
        def active_group_restrictions():
            return []

    class Engine:
        @staticmethod
        def validate(_schedule):
            return []

    class UseCases:
        _proposal_store = {"initial": base}
        _academic_data_repo = Repository()
        _scheduler_engine = Engine()

        @staticmethod
        def _build_configuration():
            return {
                "day_names": ["Dilluns", "Dimarts", "Dimecres", "Dijous", "Divendres"],
                "hour_names": [f"{8 + i // 2}:{(i % 2) * 30:02d}" for i in range(28)],
            }

        @staticmethod
        def _preferred_days_for(_assignment):
            return None

        @staticmethod
        def _build_schedule(activities):
            return activities

        @staticmethod
        def _conflict_key(conflict):
            return conflict

        @staticmethod
        def _insert_default_group_breaks(_activities):
            return _activities

        @staticmethod
        def _group_gap_violations(_activities):
            return 0

        @staticmethod
        def _resolve_consecutive_pairs(_assignments):
            return []

        @staticmethod
        def _missing_break_warnings(_activities):
            return []

        @staticmethod
        def _persist_proposal_state(*_args):
            pass

    optimizer_calls = []

    def fake_optimize(activities, *_args, **kwargs):
        optimizer_calls.append(kwargs.get("relax_fixes", False))
        if not kwargs.get("relax_fixes", False):
            raise RuntimeError("INFEASIBLE")
        return [Activity(**activity) for activity in activities], []

    optimizer_module = ModuleType("backend.services.ortools_optimizer")
    optimizer_module.optimize = fake_optimize
    optimizer_module.OptimizerError = RuntimeError
    monkeypatch.setitem(sys.modules, "backend.services.ortools_optimizer", optimizer_module)

    result = optimize_job._optimize(
        UseCases(),
        {
            "best_proposal": {"id": "initial"},
            "unscheduled_activities": [],
            "statistics": {},
        },
    )

    repaired = result["best_proposal"]["activities"]
    assert repaired[0]["day"] == repaired[1]["day"] == "Dimarts"
    assert repaired[0]["start"] == "9:00"
    assert optimizer_calls == [False, True]
    assert result["best_proposal"]["warnings"] == [
        "Reunió de coordinació «Direcció» no planificada.",
        "L'optimització estricta no ha trobat solució (INFEASIBLE); s'han flexibilitzat els fixos només com a últim recurs.",
    ]
