from types import SimpleNamespace as A

from services.fol_gpp import attach_fol_to_gpp, detached_fol

HOURS = [f"{8 + i // 2}:{(i % 2) * 30:02d}" for i in range(28)]


def act(subject, day, start, duration, group="GP", teacher="T", fixed=False):
    return A(subject=subject, day=day, start=start, duration=duration, group=group, teacher=teacher, fixed=fixed)


def test_fol_changes_day_to_sit_next_to_gpp():
    fol = act("FOL UF3", "Divendres", "20:30", 2)
    items = [act("Tipografia", "Dilluns", "16:30", 4), act("GPP", "Dilluns", "15:00", 3), fol]
    assert attach_fol_to_gpp(items, HOURS, lambda _: set(), lambda _: 0) == 1
    assert fol.day == "Dilluns"
    assert detached_fol(items, HOURS) == []


def test_nothing_moves_if_every_option_creates_a_conflict():
    fol = act("FOL UF3", "Divendres", "20:30", 2)
    items = [act("GPP", "Dilluns", "15:00", 3), fol]
    conflicts = lambda xs: {"x"} if fol.day == "Dilluns" else set()
    assert attach_fol_to_gpp(items, HOURS, conflicts, lambda _: 0) == 0
    assert (fol.day, fol.start) == ("Divendres", "20:30")
    assert detached_fol(items, HOURS) == [fol]


def test_group_without_gpp_is_ignored():
    assert detached_fol([act("FOL UF1", "Dilluns", "8:00", 4, group="Comú")], HOURS) == []
