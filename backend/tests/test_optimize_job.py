from services import optimize_job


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
