from backend.scheduler_engine.models.activity import Activity
from backend.services.lunch import ensure_lunches, lunch_broken, missing_lunches

HOURS = [f"{h}:{m}" for h in range(8, 22) for m in ("00", "30")]


def _class(ident, day, start, duration, group="GP", subject="Projectes"):
    return Activity(id=ident, teacher="Anna", subject=subject, group=group,
                    room="", day=day, start=start, duration=duration)


def test_any_wednesday_afternoon_class_requires_lunch():
    wednesday = [_class(1, "Dimecres", "16:00", 4)]
    assert missing_lunches(wednesday, HOURS) == [("Anna", "Dimecres")]
    assert missing_lunches([_class(1, "Dijous", "16:00", 4)], HOURS) == []
    assert ensure_lunches(wednesday, HOURS, lambda items: set()) == []
    assert any(a.subject == "Dinar" and a.duration == 2 for a in wednesday)


def test_wednesday_meetings_alone_do_not_require_lunch():
    meeting = [_class(1, "Dimecres", "15:00", 2, group="", subject="Coordinació")]
    assert missing_lunches(meeting, HOURS) == []


def test_generator_rejects_wednesday_without_free_hour():
    full = [({"gp"}, None, HOURS.index("12:00"), HOURS.index("17:00"))]
    assert lunch_broken(full, "Dimecres", HOURS)
    assert not lunch_broken(full, "Dijous", HOURS)
