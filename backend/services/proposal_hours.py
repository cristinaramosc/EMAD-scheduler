"""Afegeix el dinar i les hores de centre i coordinació a la proposta, abans
d'ensenyar-la, perquè acceptar-la només l'hagi de desar."""
from copy import deepcopy

try:
    from backend.application.live_schedule_use_cases import LiveScheduleUseCases
    from backend.repositories.working_timetable_repository import WorkingTimetableRepository, WorkingTimetableSnapshot
    from backend.scheduler_engine.engine import SchedulerEngine
    from backend.scheduler_engine.models.schedule import Schedule
except ModuleNotFoundError:  # pragma: no cover
    from application.live_schedule_use_cases import LiveScheduleUseCases
    from repositories.working_timetable_repository import WorkingTimetableRepository, WorkingTimetableSnapshot
    from scheduler_engine.engine import SchedulerEngine
    from scheduler_engine.models.schedule import Schedule


class _MemoryRepo(WorkingTimetableRepository):
    """Còpia temporal: no toca l'horari actiu desat."""

    def __init__(self):
        self.snapshot = WorkingTimetableSnapshot(active_schedule=[], current_proposal=None)

    def load_snapshot(self):
        return self.snapshot

    def save_snapshot(self, snapshot):
        self.snapshot = snapshot


def with_extra_hours(activities, academic_data_repo, configuration_provider):
    engine = SchedulerEngine()
    engine.configuration_provider = configuration_provider
    schedule = Schedule()
    for activity in activities:
        schedule.add(deepcopy(activity))
    engine.load(schedule)
    live = LiveScheduleUseCases(engine, _MemoryRepo(), academic_data_repo)
    live.assign_center_and_coordination_hours()
    live.assign_teacher_lunch_breaks()
    return list(engine.state.all())
