try:
    from backend.scheduler_engine.models.schedule import Schedule
    from backend.scheduler_engine.constraints.availability import AvailabilityConstraint
    from backend.scheduler_engine.constraints.group_conflict import GroupConflictConstraint
    from backend.scheduler_engine.constraints.group_time_window import GroupTimeWindowConstraint
    from backend.scheduler_engine.constraints.group_max_days import GroupMaxDaysConstraint
    from backend.scheduler_engine.constraints.group_min_daily_hours import GroupMinDailyHoursConstraint
    from backend.scheduler_engine.constraints.group_same_subject_day import GroupSameSubjectDayConstraint
    from backend.scheduler_engine.constraints.teacher_max_days import TeacherMaxDaysConstraint
    from backend.scheduler_engine.constraints.teacher_max_span import TeacherMaxSpanConstraint
    from backend.scheduler_engine.constraints.teacher_max_attendance_days import TeacherMaxAttendanceDaysConstraint
    from backend.scheduler_engine.constraints.teacher_conflict import TeacherConflictConstraint
    from backend.scheduler_engine.constraints.room_conflict import RoomConflictConstraint
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.models.schedule import Schedule
    from scheduler_engine.constraints.availability import AvailabilityConstraint
    from scheduler_engine.constraints.group_conflict import GroupConflictConstraint
    from scheduler_engine.constraints.group_time_window import GroupTimeWindowConstraint
    from scheduler_engine.constraints.group_max_days import GroupMaxDaysConstraint
    from scheduler_engine.constraints.group_min_daily_hours import GroupMinDailyHoursConstraint
    from scheduler_engine.constraints.group_same_subject_day import GroupSameSubjectDayConstraint
    from scheduler_engine.constraints.teacher_max_days import TeacherMaxDaysConstraint
    from scheduler_engine.constraints.teacher_max_span import TeacherMaxSpanConstraint
    from scheduler_engine.constraints.teacher_max_attendance_days import TeacherMaxAttendanceDaysConstraint
    from scheduler_engine.constraints.teacher_conflict import TeacherConflictConstraint
    from scheduler_engine.constraints.room_conflict import RoomConflictConstraint


class SchedulerEngine:
    def __init__(self):
        self.state = Schedule()
        # Funció que retorna la configuració vigent (restriccions de professors i
        # grups). Si hi és, cada validació de l'estat propi del motor (l'horari
        # actiu) la refresca: així mai no es valida un horari "sense restriccions"
        # (p.ex. just després d'acceptar una proposta o en arrencar l'aplicació).
        self.configuration_provider = None
        self.constraints = [
            GroupConflictConstraint(),
            AvailabilityConstraint(),
            GroupTimeWindowConstraint(),
            GroupMaxDaysConstraint(),
            GroupMinDailyHoursConstraint(),
            GroupSameSubjectDayConstraint(),
            TeacherMaxDaysConstraint(),
            TeacherMaxSpanConstraint(),
            TeacherMaxAttendanceDaysConstraint(),
            TeacherConflictConstraint(),
            RoomConflictConstraint(),
        ]

    def load(self, schedule: Schedule):
        self.state = schedule

    def move_activity(self, activity_id: int, *, day: str, start: str):
        for activity in self.state.all():
            if activity.id == activity_id:
                activity.day = day
                activity.start = start
                return activity

        return None

    def validate(self, schedule=None):
        if schedule is None:
            schedule = self.state
            if self.configuration_provider is not None:
                schedule.configuration = self.configuration_provider()
        # Note: GroupConflictConstraint enforces the rule that a parent-group
        # cannot have more than one different subject in the same slot,
        # except when the two activities correspond to 1Q and 2Q (quarter suffixes).
        # This method aggregates validations from all registered constraints.
        conflicts = []
        for c in self.constraints:
            conflicts.extend(c.validate(schedule))

        return conflicts

    def get_conflicts(self):
        return self.validate()
