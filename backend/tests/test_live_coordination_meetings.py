"""Edició en viu de les reunions de coordinació conjuntes: moure, esborrar i tornar a afegir."""

from backend.application.live_schedule_use_cases import LiveScheduleUseCases
from backend.repositories.academic_data_repository import AcademicDataRepository
from backend.repositories.working_timetable_repository import WorkingTimetableRepository, WorkingTimetableSnapshot
from backend.scheduler_engine.engine import SchedulerEngine

SUBJECT = "Coordinació conjunta · Gràfic"
TEACHERS = "Sònia, Eli, Cristina"


class _MemoryRepo(WorkingTimetableRepository):
    def __init__(self) -> None:
        self._snapshot = WorkingTimetableSnapshot()

    def load_snapshot(self) -> WorkingTimetableSnapshot:
        return self._snapshot

    def save_snapshot(self, snapshot: WorkingTimetableSnapshot) -> None:
        self._snapshot = snapshot


def _activity(activity_id, teacher, subject, day, start, group="", duration=2, fixed=False, room=""):
    return {
        "id": activity_id, "teacher": teacher, "subject": subject, "group": group, "room": room,
        "day": day, "start": start, "duration": duration, "fixed": fixed,
    }


def _live():
    repo = AcademicDataRepository()
    for name in ("Sònia", "Eli", "Cristina"):
        repo.create_teacher({"name": name})
    live = LiveScheduleUseCases(engine=SchedulerEngine(), working_timetable_repo=_MemoryRepo(), academic_data_repo=repo)
    live.load(
        [
            _activity(1, TEACHERS, SUBJECT, "Dimecres", "9:00", fixed=True),
            _activity(2, "Eli", "Mates", "Dilluns", "10:00", group="G1", room="R1"),
            _activity(3, "Cristina", "Llengua", "Dimarts", "10:00", group="G2", room="R2"),
        ]
    )
    return live


def _meetings(live):
    return [a for a in live.state()["activities"] if a["subject"] == SUBJECT]


def test_a_joint_meeting_can_be_moved_to_a_free_slot_and_stays_one_block_for_everyone():
    live = _live()

    result = live.move(1, "Dijous", "12:00")

    assert result["ok"] is True
    [meeting] = _meetings(live)
    assert (meeting["day"], meeting["start"], meeting["teacher"]) == ("Dijous", "12:00", TEACHERS)


def test_a_joint_meeting_cannot_be_moved_onto_a_class_of_any_attendee():
    live = _live()

    for day, start in (("Dilluns", "10:00"), ("Dimarts", "10:30")):  # classe de l'Eli / de la Cristina
        result = live.move(1, day, start)

        assert result["ok"] is False and result["error"] == "validation_failed"
    [meeting] = _meetings(live)
    assert (meeting["day"], meeting["start"]) == ("Dimecres", "9:00")  # no s'ha mogut


def test_a_joint_meeting_can_be_deleted_and_added_back_by_hand():
    live = _live()

    assert live.remove_activity(1)["ok"] is True
    assert _meetings(live) == []

    added = live.add_manual_activity(subject=SUBJECT, day="Dimecres", start="9:00", duration=2, teacher=TEACHERS, group="")

    assert added["ok"] is True
    [meeting] = _meetings(live)
    assert (meeting["day"], meeting["start"], meeting["teacher"]) == ("Dimecres", "9:00", TEACHERS)


def test_a_meeting_cannot_be_added_on_top_of_another_one_with_a_shared_attendee():
    live = _live()

    result = live.add_manual_activity(
        subject="Coordinació conjunta · PFI", day="Dimecres", start="9:30", duration=2, teacher="Eli, Cristina", group=""
    )

    assert result["ok"] is False and result["error"] == "validation_failed"
    assert len(_meetings(live)) == 1
