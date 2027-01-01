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
    gpp = act("GPP", "Dilluns", "15:00", 3)
    items = [gpp, fol]
    conflicts = lambda xs: {"x"} if fol.day == "Dilluns" or gpp.day == "Divendres" else set()
    assert attach_fol_to_gpp(items, HOURS, conflicts, lambda _: 0) == 0
    assert (fol.day, fol.start) == ("Divendres", "20:30")
    assert detached_fol(items, HOURS) == [fol]


def test_moves_gpp_to_fol_day_when_fol_cannot_move_to_gpp_day():
    fol = act("FOL UF3", "Divendres", "19:30", 2, teacher="Inno")
    gpp = act("GPP", "Dilluns", "15:00", 2, teacher="Cristina")
    monday_teacher_block = act("Edició", "Dilluns", "15:00", 14, group="GI", teacher="Inno")
    friday_shared_activity = act("Projectes", "Divendres", "18:30", 2, group="GI, GP")
    items = [fol, gpp, monday_teacher_block, friday_shared_activity]

    def conflict_keys(activities):
        conflicts = set()
        for index, first in enumerate(activities):
            first_slots = set(range(HOURS.index(first.start), HOURS.index(first.start) + first.duration))
            for second in activities[index + 1:]:
                if first.day != second.day:
                    continue
                second_slots = set(range(HOURS.index(second.start), HOURS.index(second.start) + second.duration))
                if not first_slots & second_slots:
                    continue
                if {name.strip() for name in first.teacher.split(",")} & {
                    name.strip() for name in second.teacher.split(",")
                }:
                    conflicts.add("teacher")
                if {name.strip() for name in first.group.split(",")} & {
                    name.strip() for name in second.group.split(",")
                }:
                    conflicts.add("group")
        return conflicts

    assert attach_fol_to_gpp(items, HOURS, conflict_keys, lambda _: 0) == 1
    assert (fol.day, fol.start) == ("Divendres", "19:30")
    assert (gpp.day, gpp.start) == ("Divendres", "20:30")
    assert detached_fol(items, HOURS) == []


def test_group_without_gpp_is_ignored():
    assert detached_fol([act("FOL UF1", "Dilluns", "8:00", 4, group="Comú")], HOURS) == []
