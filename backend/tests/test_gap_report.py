from types import SimpleNamespace as A

from services.gap_report import gap_report


def act(start, duration, teacher="T", group="GP"):
    return A(day="Dilluns", start=start, duration=duration, teacher=teacher, group=group)


def test_free_time_between_classes_counts_except_break_and_lunch():
    report = gap_report([act("9:00", 2), act("10:30", 2), act("18:00", 2, group="GI")])
    # Professor: 30 min + 6,5 h menys 1 h de dinar.
    assert report["teacher_hours"] == 6.0
    # El grup GP només té el pati de mitja hora.
    assert report["group_hours"] == 0


def test_shared_classes_count_for_each_teacher_and_group():
    report = gap_report([act("15:00", 2, "A, B", "GI, GP"), act("17:00", 2, "A, B", "GI, GP")])
    assert report["teachers"] == [{"name": "A", "hours": 1.0}, {"name": "B", "hours": 1.0}]
    assert [row["name"] for row in report["groups"]] == ["GI", "GP"]
