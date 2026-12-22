"""Redueix forats del professorat intercanviant dues classes del mateix grup.
L'alumnat ocupa exactament les mateixes franges, així que no guanya forats."""
from itertools import combinations

try:
    from backend.scheduler_engine.teacher_utils import teacher_names
    from backend.services.gap_report import gap_report
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.teacher_utils import teacher_names
    from services.gap_report import gap_report


def _key(item):
    return tuple(str(v).strip().casefold() for v in (item.subject, item.group, item.teacher))


def reduce_gaps_by_swapping(activities, hour_names, conflict_keys, can_move, max_checks=1500):
    index = {name: position for position, name in enumerate(hour_names)}
    movable = [a for a in activities if a.start in index and can_move(a)]

    def size(a):
        return max(int(a.duration or 1), 1)

    def days_of(name):
        return {a.day for a in activities if name in teacher_names(a.teacher)}

    def repeats(item):
        return any(
            o is not item and o.day == item.day
            and (o.subject, o.group) == (item.subject, item.group)
            for o in activities
        )

    def targets(a, b):
        if size(a) == size(b):
            return (b.day, b.start), (a.day, a.start)
        if a.day != b.day:
            return None
        first, second = sorted((a, b), key=lambda x: index[x.start])
        if index[first.start] + size(first) != index[second.start]:
            return None
        moved = {
            id(second): (first.day, first.start),
            id(first): (first.day, hour_names[index[first.start] + size(second)]),
        }
        return moved[id(a)], moved[id(b)]

    baseline = conflict_keys(activities)
    cost = gap_report(activities)["teacher_hours"]
    done = 0
    improved = True
    while improved and max_checks > 0:
        improved = False
        for a, b in combinations(movable, 2):
            if a.group != b.group or a.teacher == b.teacher:
                continue
            new = targets(a, b)
            if new is None or new == ((a.day, a.start), (b.day, b.start)):
                continue
            # Ningú no ha de venir un dia que ara no ve.
            if any(
                day not in days_of(name)
                for item, (day, _) in ((a, new[0]), (b, new[1]))
                for name in teacher_names(item.teacher)
            ):
                continue
            old = (a.day, a.start), (b.day, b.start)
            (a.day, a.start), (b.day, b.start) = new
            new_cost = gap_report(activities)["teacher_hours"]
            if new_cost < cost and not (old[0][0] != old[1][0] and (repeats(a) or repeats(b))):
                max_checks -= 1
                if not (conflict_keys(activities) - baseline):
                    cost, done, improved = new_cost, done + 1, True
                    continue
            (a.day, a.start), (b.day, b.start) = old
            if max_checks <= 0:
                break
    return done
