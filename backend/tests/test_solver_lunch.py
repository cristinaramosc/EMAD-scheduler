import pytest

from backend.scheduler_engine.models import GenerationContext, SchoolCalendar
from backend.scheduler_engine.solver_repair import solve_requirements
from backend.tests.test_solver_repair import _requirement

HOURS = [f"{m // 60}:{m % 60:02d}" for m in range(8 * 60, 21 * 60 + 1, 30)]


def test_solver_leaves_an_hour_for_lunch():
    pytest.importorskip("ortools")
    context = GenerationContext(
        school_calendar=SchoolCalendar(days=[0], periods_per_day=26),
        configuration={"day_names": ["Dilluns"], "hour_names": HOURS},
    )
    placed = solve_requirements(
        [_requirement("a", "1r APGI", "T", 4.0), _requirement("b", "GP", "T", 4.0)], context
    )
    assert placed and len(placed) == 2
    busy = {p for _i, _order, dur, _day, start in placed for p in range(start, start + dur)}
    assert any(not {w, w + 1} & busy for w in range(8, 15)), sorted(busy)
