"""Punts a revisar d'una proposta: esperes dels professors i FOL lluny del GPP."""
from collections import defaultdict

try:
    from backend.scheduler_engine.quarter_utils import quarter_suffix
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.quarter_utils import quarter_suffix


def _names(text):
    return [part.strip() for part in str(text or "").split(",") if part.strip()]


def quality_notes(activities, day_names, hour_names):
    index = {hour: position for position, hour in enumerate(hour_names)}

    def span(a):
        return set(range(index[a.start], index[a.start] + int(a.duration or 1)))

    placed = [a for a in activities if a.day in day_names and a.start in index]
    waits = defaultdict(list)
    for quarter in ("1q", "2q"):
        busy = defaultdict(set)
        for a in placed:
            if quarter_suffix(a.subject) in (None, quarter):
                for teacher in _names(a.teacher):
                    busy[(teacher, a.day)] |= span(a)
        for key, slots in busy.items():
            longest = gap = 0
            for position in range(min(slots), max(slots)):
                gap = 0 if position in slots else gap + 1
                longest = max(longest, gap)
            if longest >= 2:  # a partir d'1 h seguida
                waits[(*key, longest / 2)].append(quarter.upper())
    notes = [
        f"Espera: {teacher} {day.lower()}, {f'{hours:g}'.replace('.', ',')} h ({' i '.join(quarters)})."
        for (teacher, day, hours), quarters in sorted(waits.items(), key=lambda item: -item[0][2])
    ]
    for fol in placed:
        if not fol.subject.startswith("FOL"):
            continue
        for group in _names(fol.group):
            gpps = [a for a in placed if a.subject.startswith("GPP") and group in _names(a.group)]
            # Enganxades: el mateix dia i amb mitja hora de marge com a màxim.
            if gpps and not any(
                a.day == fol.day and min(abs(min(span(a)) - max(span(fol)) - 1), abs(min(span(fol)) - max(span(a)) - 1)) <= 1
                for a in gpps
            ):
                notes.append(f"{fol.subject} ({group}) queda separada del GPP.")
    return notes
