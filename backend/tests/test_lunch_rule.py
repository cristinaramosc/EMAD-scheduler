from backend.scheduler_engine.engine import SchedulerEngine
from backend.scheduler_engine.models import Activity, Schedule
from backend.services.lunch import ensure_lunches, missing_lunches

HOURS = [f"{m // 60}:{m % 60:02d}" for m in range(8 * 60, 21 * 60 + 1, 30)]


def _a(id, group, start, duration, day="Dilluns", teacher="T", subject=None):
    return Activity(id=id, teacher=teacher, subject=subject or f"S{id}", group=group,
                    room=f"R{id}", day=day, start=start, duration=duration)


def _keys(items):
    schedule = Schedule()
    for item in items:
        schedule.add(item)
    return {(c.type, c.day, c.start, frozenset(c.activities or [])) for c in SchedulerEngine().validate(schedule)}


def _solve(items):
    days = {a.id: a.day for a in items}
    assert ensure_lunches(items, HOURS, _keys) == []
    assert all(a.day == days.get(a.id, a.day) for a in items)
    assert not _keys(items)


def test_morning_and_afternoon_groups_without_free_hour():
    _solve([_a(1, "1r APGI", "10:30", 4), _a(2, "1r APGI", "12:30", 4),
            _a(3, "GP", "15:00", 4), _a(4, "", "14:30", 1, subject="Hores de centre")])


def test_first_com_on_wednesday_afternoon():
    _solve([_a(1, "2n COM", "8:30", 6, "Dimecres"), _a(2, "PFI", "11:30", 5, "Dimecres"),
            _a(3, "1r COM", "16:00", 4, "Dimecres")])


def test_only_morning_groups_do_not_need_lunch():
    assert missing_lunches([_a(1, "1r APGI", "8:30", 16)], HOURS) == []


def test_fixed_classes_are_not_moved_and_it_is_reported():
    items = [_a(1, "1r APGI", "12:00", 4), _a(2, "GP", "14:00", 4)]
    for item in items:
        item.fixed = True
    assert ensure_lunches(items, HOURS, _keys) == [("T", "Dilluns")]
    assert [a.start for a in items] == ["12:00", "14:00"]


def test_group_starts_later_so_shared_class_is_not_mid_day():
    from backend.services.shared_edges import mid_day_shared, move_shared_to_day_edges

    items = [_a(1, "GI", "15:00", 4, teacher="A"), _a(2, "GI, GP", "18:00", 2, teacher="B"),
             _a(3, "GI", "19:00", 2, teacher="C"), _a(4, "GP", "15:00", 2, teacher="D")]
    items[0].fixed = True
    assert move_shared_to_day_edges(items, HOURS, _keys, lambda _items: 0) == 1
    assert not mid_day_shared(items, HOURS)
    assert HOURS.index(items[3].start) > HOURS.index("15:00")


def test_swap_sends_the_blocking_class_to_the_old_slot():
    from backend.services.linked_activities import swap_into

    target = _a(1, "GP", "15:00", 4, day="Dimarts", teacher="A")
    blocker = _a(2, "GP", "15:00", 4, day="Dimarts", teacher="B")
    items = [target, blocker]
    assert swap_into(items, target, "Dilluns", "17:00", [blocker], HOURS, _keys, set())
    assert (blocker.day, blocker.start) == ("Dilluns", "17:00")


def test_after_a_move_other_teachers_are_not_touched():
    items = [_a(1, "1r APGI", "10:30", 8, teacher="Josep"), _a(2, "GP", "15:00", 4, teacher="Josep"),
             _a(3, "2n COM", "12:30", 4, teacher="Eli")]
    missing = ensure_lunches(items, HOURS, _keys, only={("Eli", "Dilluns")})
    assert missing == [("Josep", "Dilluns")]
    assert [a.start for a in items] == ["10:30", "15:00", "12:30"]


def test_generator_knows_when_a_day_leaves_no_lunch():
    from backend.services.lunch import lunch_broken

    morning = ({"2n com"}, None, 1, 12)      # 8:30-14:00
    wednesday = ({"1r com"}, None, 16, 20)   # 16:00-18:00
    assert lunch_broken([morning, wednesday, ({"pfi"}, None, 12, 16)], "Dimecres", HOURS)
    assert not lunch_broken([wednesday, ({"2n com"}, None, 1, 8)], "Dimecres", HOURS)
    assert not lunch_broken([morning, ({"pfi"}, None, 12, 16)], "Dilluns", HOURS)
