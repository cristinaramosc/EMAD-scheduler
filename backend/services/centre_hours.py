"""Les hores de centre s'aparten per deixar pas a una classe que es mou a mà."""
import json
from pathlib import Path

RULES_PATH = Path(__file__).resolve().parents[1] / "data" / "regles_horari.json"
SUBJECT = "hores de centre"


def _teachers(activity):
    return {name.strip() for name in str(activity.teacher or "").split(",") if name.strip()}


def _latest_end():
    """Hora límit de les hores de centre per professor (p. ex. només al matí)."""
    try:
        return json.loads(RULES_PATH.read_text(encoding="utf-8")).get("hores_centre_fins", {})
    except (OSError, ValueError):
        return {}


def make_way(activities, moved_ids, day_names, hour_names, new_conflict_ids):
    """Recol·loca les hores de centre que xoquen amb les activitats mogudes.

    Primer el mateix dia i després altres dies en què el professor ja hi és, tan
    a prop com es pugui de la seva feina. `new_conflict_ids()` retorna les ids
    implicades en conflictes nous. Retorna {id: (dia, hora)} amb les posicions
    anteriors de les que s'han mogut.
    """
    index = {hour: position for position, hour in enumerate(hour_names)}

    def span(activity):
        first = index.get(activity.start, 0)
        return set(range(first, first + max(int(activity.duration or 1), 1)))

    moved = [a for a in activities if a.id in moved_ids]
    displaced = [
        a for a in activities
        if a.id not in moved_ids and not getattr(a, "fixed", False)
        and str(a.subject or "").strip().casefold() == SUBJECT
        and any(a.day == m.day and _teachers(a) & _teachers(m) and span(a) & span(m) for m in moved)
    ]
    previous = {}
    latest = _latest_end()
    for item in displaced:
        original = (item.day, item.start)
        others = [a for a in activities if a is not item and _teachers(a) & _teachers(item)]
        worked = {a.day for a in others if str(a.subject or "").strip().casefold() != SUBJECT}
        length = max(int(item.duration or 1), 1)
        end = min([index.get(latest.get(t), len(hour_names) - 1) for t in _teachers(item)], default=len(hour_names) - 1)
        candidates = []
        for day in day_names:
            if day != original[0] and day not in worked:
                continue
            busy = set().union(*(span(a) for a in others if a.day == day), set())
            # L'última etiqueta només marca el final de la jornada.
            for first in range(end - length + 1):
                distance = min((min(abs(first - b - 1), abs(first + length - b)) for b in busy), default=0)
                outside = first < index.get("10:00", 0) or first + length > index.get("19:00", end)
                candidates.append((outside, day != original[0], distance, abs(first - index.get(original[1], 0)), day, first))
        for *_, day, first in sorted(candidates):
            item.day, item.start = day, hour_names[first]
            if item.id not in new_conflict_ids():
                previous[item.id] = original
                break
        else:
            item.day, item.start = original
    return previous
