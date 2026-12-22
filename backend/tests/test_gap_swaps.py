from types import SimpleNamespace as A

from services.gap_swaps import reduce_gaps_by_swapping
from services.gap_report import gap_report

HOURS = ["8:00", "8:30", "9:00", "9:30", "10:00", "10:30", "11:00", "11:30", "12:00"]


def act(teacher, group, start):
    return A(teacher=teacher, group=group, subject=teacher + group, day="Dilluns", start=start, duration=2)


def test_swapping_two_classes_of_a_group_removes_a_teacher_gap():
    items = [act("Ana", "X", "8:00"), act("Bo", "G", "9:00"), act("Ana", "G", "11:00")]
    assert gap_report(items)["teacher_hours"] == 2
    reduce_gaps_by_swapping(items, HOURS, lambda _: set(), lambda a: a.group == "G")
    assert gap_report(items)["teacher_hours"] == 0
    assert sorted(a.start for a in items if a.group == "G") == ["11:00", "9:00"]
