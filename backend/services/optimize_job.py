"""Genera la proposta i l'optimitza en segon pla (una sola feina alhora)."""
import json
import threading
import time
import traceback
import uuid
from dataclasses import replace
from pathlib import Path

try:
    from backend.application.serializers import serialize_activity, serialize_conflict, serialize_proposal
    from backend.services.fol_gpp import attach_fol_to_gpp, detached_fol
    from backend.services.lunch import ensure_lunches, lunch_warnings
    from backend.services.quality_summary import quality_notes
    from backend.services.shared_edges import mid_day_shared, move_shared_to_day_edges
except ModuleNotFoundError:  # pragma: no cover
    from application.serializers import serialize_activity, serialize_conflict, serialize_proposal
    from services.fol_gpp import attach_fol_to_gpp, detached_fol
    from services.lunch import ensure_lunches, lunch_warnings
    from services.quality_summary import quality_notes
    from services.shared_edges import mid_day_shared, move_shared_to_day_edges

RULES_PATH = Path(__file__).resolve().parents[1] / "data" / "regles_horari.json"
_LOCK = threading.Lock()
_STOP = threading.Event()
_JOB = {"state": "idle", "progress": 0.0, "message": "", "result": None}


def status():
    job = dict(_JOB)
    started = job.pop("started", None)
    job["elapsed"] = int(time.time() - started) if started else 0
    return job


def stop():
    _STOP.set()
    return status()


def start(use_cases):
    with _LOCK:
        if _JOB["state"] != "running":
            _STOP.clear()
            _JOB.update(state="running", progress=0.0, message="Generant el punt de partida", result=None, started=time.time())
            threading.Thread(target=_run, args=(use_cases,), daemon=True).start()
    return status()


def _progress(value, message):
    _JOB.update(progress=round(value, 3), message=message)


def _run(use_cases):
    try:
        result = use_cases.generate_proposals([])
        # Mostra la proposta inicial sense esperar les fases llargues de l'optimitzador.
        # Això permet a la interfície presentar un calendari usable mentre continua
        # millorant-lo en segon pla.
        if result.get("best_proposal"):
            _JOB.update(
                progress=0.15,
                message="Proposta inicial disponible · optimitzant",
                result=result,
            )
        if result.get("best_proposal"):
            try:
                result = _optimize(use_cases, result)
            except Exception as exc:  # es conserva la proposta del generador actual
                traceback.print_exc()
                best = result["best_proposal"]
                best["warnings"] = [*best["warnings"], f"Optimització no aplicada: {exc}"]
        _JOB.update(state="done", progress=1.0, message="", result=result)
    except Exception as exc:
        traceback.print_exc()
        _JOB.update(state="error", message=str(exc))


def _fixed(assignments, rules, hour_names):
    ignored = rules["fixos_ignorats"]
    fixes = []
    for item in assignments:
        subject, teacher = str(item.get("subject") or ""), str(item.get("teacher") or "").strip()
        day, start = item.get("fixed_day"), item.get("fixed_start")
        name = subject.casefold()
        free = teacher in ignored["professors"] or (
            any(word in name for word in ignored["assignatures_amb"])
            and not any(word in name for word in ignored["excepte"])
        )
        if free or not (day or start):
            continue
        hour = None
        if start:
            h, m = str(start).split(":")[:2]
            hour = f"{int(h)}:{int(m):02d}"
            hour = hour if hour in hour_names else None
        fixes.append((subject, item.get("group"), teacher, day or None, hour))
    return fixes


def _optimize(use_cases, result):
    # Import diferit: sense OR-Tools l'app continua funcionant amb el generador actual.
    try:
        from backend.services.ortools_optimizer import OptimizerError, optimize
    except ModuleNotFoundError:  # pragma: no cover
        from services.ortools_optimizer import OptimizerError, optimize

    rules = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    base = use_cases._proposal_store[result["best_proposal"]["id"]]
    repo = use_cases._academic_data_repo
    assignments = repo.active_canonical_assignments()
    config = use_cases._build_configuration()
    days, hours = config["day_names"], config["hour_names"]

    activities = [serialize_activity(a) for a in base.activities]
    next_id = max((a["id"] for a in activities), default=0)
    for pending in result.get("unscheduled_activities") or []:
        next_id += 1
        activities.append({**pending, "id": next_id, "day": "", "start": "", "fixed": False})
        activities[-1].pop("reason", None)

    preferred = []
    for item in assignments:
        wanted = str(use_cases._preferred_days_for(item) or "").strip()
        if wanted in days:
            preferred.append((item.get("subject"), item.get("group"), wanted))
    locked = {r.get("group") for r in repo.active_group_restrictions() if r.get("locked")}

    fixes = _fixed(assignments, rules, hours)
    seconds = float(rules.get("minuts", 15)) * 60
    try:
        optimized, notes = optimize(
            activities, config, rules, fixes, preferred, locked,
            seconds, _progress, _STOP.is_set,
        )
    except OptimizerError as strict_error:
        optimized, notes = optimize(
            activities, config, rules, fixes, preferred, locked,
            seconds, _progress, _STOP.is_set, relax_fixes=True,
        )
        notes.insert(
            0,
            f"L'optimització estricta no ha trobat solució ({strict_error}); "
            "s'han flexibilitzat els fixos només com a últim recurs.",
        )

    def conflict_keys(items):
        return {
            use_cases._conflict_key(conflict)
            for conflict in use_cases._scheduler_engine.validate(use_cases._build_schedule(list(items)))
        }

    use_cases._insert_default_group_breaks(optimized)
    attach_fol_to_gpp(optimized, hours, conflict_keys, use_cases._group_gap_violations)
    move_shared_to_day_edges(optimized, hours, conflict_keys, use_cases._group_gap_violations)
    ensure_lunches(
        optimized,
        hours,
        conflict_keys,
        use_cases._resolve_consecutive_pairs(assignments),
    )

    conflicts = use_cases._scheduler_engine.validate(use_cases._build_schedule(list(optimized)))
    coordination_warnings = [
        warning
        for warning in base.warnings or []
        if isinstance(warning, str) and warning.startswith("Reunió de coordinació")
    ]
    fol_warnings = [
        f"No es compleix: {item.subject} ({item.teacher}, {item.group}) no queda enganxat a cap GPP."
        for item in detached_fol(optimized, hours)
    ] + [
        f"No es compleix: {item.subject} ({item.teacher}, {item.group}) queda enmig del dia."
        for item in mid_day_shared(optimized, hours)
    ]
    proposal = replace(
        base,
        id=str(uuid.uuid4()),
        activities=optimized,
        conflicts=conflicts,
        warnings=[
            *coordination_warnings,
            *notes,
            *fol_warnings,
            *quality_notes(optimized, days, hours),
            *use_cases._missing_break_warnings(optimized),
            *lunch_warnings(optimized, hours),
        ],
        metadata={"unscheduled_activities": []},
    )
    use_cases._proposal_store[proposal.id] = proposal
    statistics = {**result.get("statistics", {}), "optimizer": "ortools"}
    use_cases._persist_proposal_state(proposal, statistics, [])
    serialized = serialize_proposal(proposal)
    return {
        **result,
        "best_proposal": serialized,
        "proposals": [serialized],
        "scores": [proposal.score],
        "conflicts": [[serialize_conflict(c) for c in conflicts]],
        "statistics": statistics,
        "unscheduled_activities": [],
    }
