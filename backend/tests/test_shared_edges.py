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


def test_a_group_may_start_later_so_the_shared_class_ends_both_days():
    from types import SimpleNamespace as A
    from services.shared_edges import mid_day_shared, move_shared_to_day_edges

    hours = [f"{h}:{m:02d}" for h in range(15, 22) for m in (0, 30)]

    def act(teacher, group, start, duration):
        return A(teacher=teacher, group=group, subject=teacher + group + start, day="Dimarts",
                 start=start, duration=duration, fixed=False)

    shared = act("Sonia", "GI, GP", "18:00", 4)
    items = [
        act("Cristina", "GP", "15:00", 4), act("Eli", "GP", "17:00", 2), shared,
        act("Cris", "GP", "20:00", 3),
        act("Sonia", "GI", "16:00", 2), act("Bego", "GI", "17:00", 2),
    ]
    assert mid_day_shared(items, hours)
    move_shared_to_day_edges(items, hours, lambda _: set(), lambda _: 0)
    assert not mid_day_shared(items, hours)
    assert shared.start == "19:30"
    assert min(a.start for a in items if a.group == "GI") == "17:30"
