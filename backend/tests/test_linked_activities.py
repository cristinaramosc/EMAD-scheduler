"""Quan es mou una activitat, les lligades (parella 1Q/2Q, "Consecutiva amb") es mouen amb ella."""

from backend.scheduler_engine.models import Activity
from backend.services.linked_activities import linked_partners, move_linked

_HOURS = [f"{8 + i // 2}:{'00' if i % 2 == 0 else '30'}" for i in range(28)]


def _act(id_, subject, start, duration, teacher="Cristina", group="2n COM", day="Dilluns"):
    return Activity(id=id_, teacher=teacher, subject=subject, group=group, room="", day=day, start=start, duration=duration)


def test_quarter_partner_moves_with_the_same_slot():
    first = _act(1, "Espais 1Q", "10:00", 3)
    second = _act(2, "Impressió 3D 2Q", "10:00", 3)
    other = _act(3, "Taller", "13:00", 3, teacher="Jordi")
    partners = linked_partners([first, second, other], first, _HOURS)
    assert [(p.id, offset) for p, offset in partners] == [(2, 0)]
    previous = move_linked(partners, "Dimarts", "15:00", _HOURS)
    assert (second.day, second.start) == ("Dimarts", "15:00")
    assert previous == {2: ("Dilluns", "10:00")}


def test_consecutive_partner_keeps_its_distance():
    a = _act(1, "GPP", "15:00", 3, teacher="Bego", group="GI")
    b = _act(2, "FOL GPP", "16:30", 2, teacher="Bego", group="GI")
    far = _act(3, "FOL GPP", "20:00", 2, teacher="Bego", group="GI", day="Dimecres")
    pairs = [({"subject": "GPP", "group": "GI", "teacher": "Bego"}, {"subject": "FOL GPP", "group": "GI", "teacher": "Bego"})]
    partners = linked_partners([a, b, far], a, _HOURS, pairs)
    assert [(p.id, offset) for p, offset in partners] == [(2, 3)]
    # i al revés: movent la segona, la primera va al davant
    back = linked_partners([a, b], b, _HOURS, pairs)
    assert [(p.id, offset) for p, offset in back] == [(1, -3)]
    move_linked(partners, "Dijous", "17:00", _HOURS)
    assert (b.day, b.start) == ("Dijous", "18:30")


def test_non_adjacent_consecutive_activity_is_not_linked():
    a = _act(1, "GPP", "15:00", 3, teacher="Bego", group="GI")
    b = _act(2, "FOL GPP", "19:00", 2, teacher="Bego", group="GI")
    pairs = [({"subject": "GPP", "group": "GI", "teacher": "Bego"}, {"subject": "FOL GPP", "group": "GI", "teacher": "Bego"})]
    assert linked_partners([a, b], a, _HOURS, pairs) == []


def test_partner_that_would_leave_the_grid_stays_put():
    a = _act(1, "GPP", "15:00", 3, teacher="Bego", group="GI")
    b = _act(2, "FOL GPP", "16:30", 2, teacher="Bego", group="GI")
    pairs = [({"subject": "GPP", "group": "GI", "teacher": "Bego"}, {"subject": "FOL GPP", "group": "GI", "teacher": "Bego"})]
    partners = linked_partners([a, b], a, _HOURS, pairs)
    assert move_linked(partners, "Dimarts", "21:00", _HOURS) == {}
    assert (b.day, b.start) == ("Dilluns", "16:30")
