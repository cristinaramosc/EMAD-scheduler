from __future__ import annotations

from typing import Any, Dict, List

try:
    from backend.scheduler_engine.models import Activity, ScheduleProposal
    from backend.services.gap_report import gap_report
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.models import Activity, ScheduleProposal
    from services.gap_report import gap_report


def serialize_activity(activity: Activity) -> Dict[str, Any]:
    return {
        "id": activity.id,
        "teacher": activity.teacher,
        "subject": activity.subject,
        "group": activity.group,
        "room": activity.room,
        "day": activity.day,
        "start": activity.start,
        "duration": activity.duration,
        "fixed": bool(getattr(activity, "fixed", False)),
    }


def serialize_conflict(conflict: Any) -> Dict[str, Any]:
    return {
        "type": conflict.type,
        "message": conflict.message,
        "teacher": getattr(conflict, "teacher", None),
        "day": getattr(conflict, "day", None),
        "start": getattr(conflict, "start", None),
        "activities": getattr(conflict, "activities", []),
    }


def serialize_proposal(proposal: ScheduleProposal | None) -> Dict[str, Any] | None:
    if proposal is None:
        return None

    return {
        "id": proposal.id,
        "activities": [serialize_activity(activity) for activity in proposal.activities],
        "score": proposal.score,
        "warnings": proposal.warnings,
        "conflicts": [serialize_conflict(conflict) for conflict in proposal.conflicts],
        # Parelles "Consecutiva amb" que no han quedat una darrere l'altra, i classes que
        # cauen fora del seu dia preferit.
        "unjoined_consecutive": list((proposal.metadata or {}).get("unjoined_consecutive") or []),
        "preferred_day_misses": int((proposal.metadata or {}).get("preferred_day_misses") or 0),
        # Límits cedits per poder col·locar-ho tot (dies d'assistència, repartiment en més dies).
        "relaxations": list((proposal.metadata or {}).get("relaxations") or []),
        # Forats per professor i per grup, per comparar propostes i generadors.
        "gaps": gap_report(proposal.activities),
    }


def serialize_conflicts(conflicts: List[Any]) -> List[Dict[str, Any]]:
    return [serialize_conflict(conflict) for conflict in conflicts]
