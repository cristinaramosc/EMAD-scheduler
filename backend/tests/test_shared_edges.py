from types import SimpleNamespace as A

from services.shared_edges import mid_day_shared, move_shared_to_day_edges

HOURS = [f"{8 + i // 2}:{(i % 2) * 30:02d}" for i in range(28)]


def act(subject, start, duration, group, teacher):
    return A(subject=subject, day="Dimarts", start=start, duration=duration, group=group, teacher=teacher, fixed=False)


def test_shared_subject_in_the_middle_moves_to_an_edge_for_both_groups():
    shared = act("Comunicació 2Q", "17:00", 4, "GI, GP", "S")
    items = [
        act("GPP", "15:00", 4, "GI", "B"), shared,
        act("Projecte", "15:00", 4, "GP", "C"), act("GPP", "19:00", 3, "GP", "C"),
    ]
    assert mid_day_shared(items, HOURS) == [shared]
    assert move_shared_to_day_edges(items, HOURS, lambda _: set(), lambda _: 0) == 1
    assert mid_day_shared(items, HOURS) == []
    assert shared.start == "15:00"
