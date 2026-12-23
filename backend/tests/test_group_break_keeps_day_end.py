from backend.scheduler_engine.models import Activity
from backend.tests.test_same_subject_day_and_breaks import _build_live_use_cases


def _setup(*blocks):
    live = _build_live_use_cases()
    for index, (start, duration) in enumerate(blocks, 1):
        live._engine.state.add(Activity(
            id=index, teacher=f"T{index}", subject=f"S{index}", group="2n COM",
            room=f"R{index}", day="Dilluns", start=start, duration=duration,
        ))
    live._ensure_active_schedule_from_proposal = lambda: None
    return live


def _starts(live):
    return {a.id: a.start for a in live._engine.state.all()}


def test_uses_an_existing_gap_without_moving_anything():
    live = _setup(("8:00", 4), ("10:30", 4), ("12:30", 4))
    assert live.toggle_group_break("2n COM", "Dilluns")["ok"]
    assert _starts(live) == {1: "8:00", 2: "10:30", 3: "12:30"}


def test_moves_earlier_classes_up_so_the_day_end_does_not_change():
    live = _setup(("8:30", 4), ("10:30", 4), ("12:30", 4))
    assert live.toggle_group_break("2n COM", "Dilluns")["ok"]
    assert _starts(live) == {1: "8:00", 2: "10:30", 3: "12:30"}


def test_delays_later_classes_only_when_the_day_already_starts_at_eight():
    live = _setup(("8:00", 4), ("10:00", 4), ("12:00", 4))
    assert live.toggle_group_break("2n COM", "Dilluns")["ok"]
    assert _starts(live) == {1: "8:00", 2: "10:30", 3: "12:30"}


def test_moving_a_2n_com_class_leaves_gp_as_it_was():
    live = _setup(("8:00", 4), ("12:00", 4))
    for index, (start, duration, group) in enumerate(
        [("10:30", 8, "1r APGI"), ("15:00", 4, "GP")], 10
    ):
        live._engine.state.add(Activity(
            id=index, teacher="Josep", subject=f"S{index}", group=group,
            room=f"R{index}", day="Dilluns", start=start, duration=duration,
        ))
    assert live.move_with_reflow(2, "Dilluns", "12:30")["ok"]
    assert _starts(live) == {1: "8:00", 2: "12:30", 10: "10:30", 11: "15:00"}


def test_break_is_applied_to_the_shown_proposal():
    live = _setup()
    repo = live._working_timetable_repo
    snapshot = repo.load_snapshot()
    snapshot.current_proposal = {"id": "p", "activities": [
        dict(id=i, teacher=f"T{i}", subject=f"S{i}", group="2n COM", room=f"R{i}",
             day="Dilluns", start=start, duration=4)
        for i, start in ((1, "8:30"), (2, "10:30"), (3, "12:30"))
    ]}
    repo.save_snapshot(snapshot)
    assert live.toggle_group_break("2n COM", "Dilluns")["ok"]
    shown = repo.load_snapshot().current_proposal["activities"]
    assert {a["id"]: a["start"] for a in shown} == {1: "8:00", 2: "10:30", 3: "12:30"}
    assert not live._engine.state.all()
