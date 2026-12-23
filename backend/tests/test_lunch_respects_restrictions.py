from backend.scheduler_engine.models import Activity
from backend.tests.test_same_subject_day_and_breaks import _build_live_use_cases


def _add(live, id, group, start, duration, teacher="T"):
    live._engine.state.add(Activity(
        id=id, teacher=teacher, subject=f"S{id}", group=group, room=f"R{id}",
        day="Monday", start=start, duration=duration,
    ))


def test_lunch_never_pushes_a_class_into_an_unavailable_slot():
    live = _build_live_use_cases()
    live._ensure_active_schedule_from_proposal = lambda: None
    hours = [f"{m // 60}:{m % 60:02d}" for m in range(8 * 60, 21 * 60 + 1, 30)]
    blocked = {("teacher", "T"): {(0, i) for i in range(26) if i < 4 or i >= 16}}  # només 10:00-16:00
    base = live._engine.configuration_provider
    live._engine.configuration_provider = lambda: {**base(), "blocked_slots": blocked}
    _add(live, 1, "1r APGI", "10:00", 8)
    _add(live, 2, "GP", "14:00", 4)
    live._engine.state.all()[-1].fixed = True
    missing = live.assign_teacher_lunch_breaks()["skipped_no_slot"]
    starts = {a.id: a.start for a in live._engine.state.all()}
    assert not [c for c in live._engine.validate() if c.type == "teacher_unavailable"]
    assert missing == [{"teacher": "T", "day": "Monday"}] and starts == {1: "10:00", 2: "14:00"}
