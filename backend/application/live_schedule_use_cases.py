from __future__ import annotations

import ast

from typing import Any, Dict, List, Optional

try:
    from backend.repositories.working_timetable_repository import WorkingTimetableRepository, WorkingTimetableSnapshot
    from backend.scheduler_engine.engine import SchedulerEngine
    from backend.scheduler_engine.models.activity import Activity
    from backend.scheduler_engine.models.schedule import Schedule
    from backend.repositories.academic_data_repository import AcademicDataRepository
    from backend.scheduler_engine.quarter_utils import group_names, is_valid_quarter_pair, parent_and_quarter as _parent_and_quarter, quarter_suffix
    from backend.scheduler_engine.teacher_utils import teacher_names
    from backend.scheduler_engine.subject_utils import (
        FIXED_MEETING_BLOCKS,
        FIXED_MEETING_DAY,
        is_non_class_subject,
        is_tutoria_subject,
    )
    from backend.services.contract_hours import contract_hours
    from backend.services.lunch import affected_days, ensure_lunches
    from backend.services.split_shift import split_shift_teacher_names
    from backend.services.linked_activities import blocked_message, linked_partners, move_linked, swap_into
    from backend.services.centre_hours import make_way
    from backend.services.coordination_meetings import is_joint_coordination_subject
    from backend.services.schedule_pdf_exporter import classify_activity
except ModuleNotFoundError:  # pragma: no cover
    from repositories.working_timetable_repository import WorkingTimetableRepository, WorkingTimetableSnapshot
    from scheduler_engine.engine import SchedulerEngine
    from scheduler_engine.models.activity import Activity
    from scheduler_engine.models.schedule import Schedule
    from repositories.academic_data_repository import AcademicDataRepository
    from scheduler_engine.quarter_utils import group_names, is_valid_quarter_pair, parent_and_quarter as _parent_and_quarter, quarter_suffix
    from scheduler_engine.teacher_utils import teacher_names
    from scheduler_engine.subject_utils import (
        FIXED_MEETING_BLOCKS,
        FIXED_MEETING_DAY,
        is_non_class_subject,
        is_tutoria_subject,
    )
    from services.contract_hours import contract_hours
    from services.lunch import affected_days, ensure_lunches
    from services.split_shift import split_shift_teacher_names
    from services.linked_activities import blocked_message, linked_partners, move_linked, swap_into
    from services.centre_hours import make_way
    from services.coordination_meetings import is_joint_coordination_subject
    from services.schedule_pdf_exporter import classify_activity

from .serializers import serialize_activity, serialize_conflicts


class _MemoryRepo(WorkingTimetableRepository):
    """Còpia de treball en memòria: no toca res del que hi ha desat."""

    def __init__(self):
        self.snapshot = WorkingTimetableSnapshot(active_schedule=[], current_proposal=None)

    def load_snapshot(self):
        return self.snapshot

    def save_snapshot(self, snapshot):
        self.snapshot = snapshot


class LiveScheduleUseCases:
    def __init__(
        self,
        engine: Any,
        working_timetable_repo: WorkingTimetableRepository,
        academic_data_repo: Optional[AcademicDataRepository] = None,
    ) -> None:
        self._engine = engine
        self._working_timetable_repo = working_timetable_repo
        self._academic_data_repo = academic_data_repo

    def load(self, activities: List[Dict[str, Any]]) -> Dict[str, Any]:
        schedule = Schedule()
        for activity in activities:
            schedule.add(Activity(**activity))

        self._engine.load(schedule)
        self._persist_active_schedule(clear_proposal=True)
        return {"status": "ok", "loaded": len(schedule.all())}

    def state(self, conflicts: List[Any] | None = None) -> Dict[str, Any]:
        if conflicts is not None:
            return {
                "activities": [
                    serialize_activity(activity)
                    for activity in self._engine.state.all()
                ],
                "conflicts": serialize_conflicts(conflicts),
                "proposal": None,
                "generation_stats": None,
                "unscheduled_activities": [],
            }

        snapshot = self._working_timetable_repo.load_snapshot()
        if snapshot.current_proposal is not None:
            proposal_payload = dict(snapshot.current_proposal)
            return {
                "activities": proposal_payload.get("activities", []),
                "conflicts": proposal_payload.get("conflicts", []),
                "proposal": proposal_payload,
                "generation_stats": snapshot.generation_stats,
                "unscheduled_activities": snapshot.unscheduled_activities,
            }

        active_conflicts = self._engine.validate()
        return {
            "activities": [
                serialize_activity(activity)
                for activity in self._engine.state.all()
            ],
            "conflicts": serialize_conflicts(active_conflicts),
            "proposal": None,
            "generation_stats": None,
            "unscheduled_activities": [],
        }

    def teacher_schedule(self, teacher_name: str) -> Dict[str, Any]:
        current_state = self.state()
        activities = [
            activity
            for activity in current_state.get("activities", [])
            if teacher_name in teacher_names(activity.get("teacher"))
        ]
        return {
            "teacher": teacher_name,
            "activities": activities,
        }

    def room_schedule(self, room_name: str) -> Dict[str, Any]:
        current_state = self.state()
        activities = [
            activity
            for activity in current_state.get("activities", [])
            if activity.get("room") == room_name
        ]
        return {
            "room": room_name,
            "activities": activities,
        }

    def export_activities(self) -> List[Dict[str, Any]]:
        """Activitats per a l'exportació (Excel/PDF), amb el nom del tutor/a
        de cada grup afegit com a `tutor_name`.

        El nom del tutor no viu a l'activitat, sinó a la fitxa del grup de
        les dades acadèmiques; per això la capçalera "Tutor/a del grup" de
        l'exportació sortia sempre buida. S'afegeix com a `tutor_name` (i no
        com a `tutor`) perquè `is_tutor`/`tutor` són els camps que marquen una
        activitat com a "TUTOR/A" a la graella del PDF.
        """
        activities = self.state().get("activities", [])
        return self._add_tutor_names(activities)

    def export_active_activities(self) -> List[Dict[str, Any]]:
        """Retorna l'horari actiu, sense substituir-lo per una proposta pendent."""
        activities = [
            serialize_activity(activity)
            for activity in self._engine.state.all()
        ]
        return self._add_tutor_names(activities)

    def _add_tutor_names(self, activities: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        tutor_by_group = self._group_tutors_by_individual_name()
        if not tutor_by_group:
            return activities

        enriched: List[Dict[str, Any]] = []
        for activity in activities:
            tutor = self._resolve_group_tutor(activity.get("group"), tutor_by_group)
            enriched.append({**activity, "tutor_name": tutor} if tutor else activity)
        return enriched

    def export_teachers(self) -> List[Dict[str, Any]]:
        """Professors de les dades acadèmiques (nom i nom de la coordinació),
        per pintar el bloc de coordinació a l'exportació en PDF."""
        if self._academic_data_repo is None:
            return []
        return list(self._academic_data_repo.list_teachers())

    def _group_tutors_by_individual_name(self) -> Dict[str, str]:
        """Mapa {nom de grup individual normalitzat: tutor/a} a partir de les
        dades acadèmiques. Els grups combinats ('GI, GP') compten per a cada
        nom individual."""
        if self._academic_data_repo is None:
            return {}

        tutor_by_group: Dict[str, str] = {}
        for group in self._academic_data_repo.list_groups():
            tutor = str(group.get("tutor") or "").strip()
            if not tutor:
                continue
            for name in group_names(group.get("name")):
                tutor_by_group.setdefault(name, tutor)
        return tutor_by_group

    @staticmethod
    def _resolve_group_tutor(group_field: Any, tutor_by_group: Dict[str, str]) -> str:
        for name in group_names(group_field):
            tutor = tutor_by_group.get(name)
            if tutor:
                return tutor
        return ""

    @staticmethod
    def _conflict_key(conflict: Any) -> tuple:
        return (
            conflict.type,
            conflict.day,
            conflict.start,
            conflict.teacher,
            conflict.room,
            frozenset(conflict.activities or []),
        )

    def _ensure_active_schedule_from_proposal(self) -> None:
        """Si l'horari que es veu a la interfície és encara una proposta
        sense acceptar (`current_proposal` al snapshot), la carrega al
        motor com a horari actiu abans que cap operació manual (moure,
        afegir un descans, etc.) hi actuï.

        Sense això, aquests mètodes treballaven sempre sobre
        `self._engine.state`, que continua buit fins que es fa un
        `accept_proposal` explícit. Com que `state()` ensenya
        `current_proposal` mentre existeixi, la interfície mostrava un
        horari ple mentre el motor no tenia cap activitat carregada:
        exactament el motiu del "cap classe aquell dia per aquest grup"
        en activar un descans sobre una proposta acabada de generar.
        """
        if self._engine.state.all():
            return

        snapshot = self._working_timetable_repo.load_snapshot()
        if snapshot.current_proposal is None:
            return

        proposal_activities = snapshot.current_proposal.get("activities", [])
        schedule = Schedule()
        for activity in proposal_activities:
            schedule.add(Activity(**activity))

        self._engine.load(schedule)
        self._persist_active_schedule(clear_proposal=True)

    def _quarter_partner(self, activity: Activity) -> Optional[Activity]:
        quarter = quarter_suffix(activity.subject)
        if quarter not in {"1q", "2q"}:
            return None
        teacher_names = {
            str(name).strip().casefold()
            for name in str(activity.teacher or "").split(",")
            if str(name).strip()
        }
        for candidate in self._engine.state.all():
            if candidate.id == activity.id:
                continue
            candidate_quarter = quarter_suffix(candidate.subject)
            if candidate_quarter == quarter or candidate_quarter not in {"1q", "2q"}:
                continue
            if not is_valid_quarter_pair(activity.group, activity.subject, candidate.group, candidate.subject):
                continue
            candidate_teachers = {
                str(name).strip().casefold()
                for name in str(candidate.teacher or "").split(",")
                if str(name).strip()
            }
            if teacher_names and candidate_teachers and teacher_names.isdisjoint(candidate_teachers):
                continue
            return candidate
        return None

    def _consecutive_pairs(self) -> List[tuple]:
        """Parelles "Consecutiva amb" de les assignacions actives (buit si no hi ha dades)."""
        if self._academic_data_repo is None:
            return []
        try:
            from backend.application.scheduler_use_cases import SchedulerUseCases
        except ModuleNotFoundError:  # pragma: no cover
            from application.scheduler_use_cases import SchedulerUseCases
        return SchedulerUseCases._resolve_consecutive_pairs(self._academic_data_repo.active_canonical_assignments())

    def _linked_to(self, activity: Activity) -> List[tuple]:
        hour_names, _ = self._half_hour_grid()
        return linked_partners(self._engine.state.all(), activity, hour_names, self._consecutive_pairs())

    def move(self, activity_id: int, day: str, start: str) -> Dict[str, Any]:
        self._ensure_active_schedule_from_proposal()
        activity = next((item for item in self._engine.state.all() if item.id == activity_id), None)
        if activity is None:
            return {
                "ok": False,
                "error": "activity_not_found",
                **self.state(),
            }

        links = self._linked_to(activity)
        moved = [activity] + [partner for partner, _offset in links]

        baseline_conflicts = self._engine.validate()
        baseline_keys = {self._conflict_key(conflict) for conflict in baseline_conflicts}

        previous_positions = {item.id: (item.day, item.start) for item in moved}
        activity.day = day
        activity.start = start
        move_linked(links, day, start, self._half_hour_grid()[0])

        conflicts = self._engine.validate()
        new_conflicts = [
            conflict for conflict in conflicts if self._conflict_key(conflict) not in baseline_keys
        ]

        if new_conflicts:
            for item in moved:
                item.day, item.start = previous_positions[item.id]
            return {
                "ok": False,
                "error": "validation_failed",
                "conflicts": serialize_conflicts(new_conflicts),
                **self.state(conflicts=new_conflicts),
            }

        self._persist_active_schedule(clear_proposal=False)
        return {
            "ok": True,
            **self.state(),
        }

    def move_with_reflow(self, activity_id: int, day: str, start: str) -> Dict[str, Any]:
        """Mou una activitat i reubica en cascada les que bloquegen el destí."""
        self._ensure_active_schedule_from_proposal()
        activities = self._engine.state.all()
        target = next((item for item in activities if item.id == activity_id), None)
        if target is None:
            return {"ok": False, "error": "activity_not_found", **self.state()}

        baseline_keys = {self._conflict_key(conflict) for conflict in self._engine.validate()}
        original_positions = {item.id: (item.day, item.start) for item in activities}
        hour_names, _hour_index = self._half_hour_grid()
        consecutive_pairs = self._consecutive_pairs()
        target_links = linked_partners(activities, target, hour_names, consecutive_pairs)
        locked_ids = {partner.id for partner, _offset in target_links}
        target.day = day
        target.start = start
        move_linked(target_links, day, start, hour_names)
        visited = set()
        make_way(
            activities, {target.id, *locked_ids},
            ["Dilluns", "Dimarts", "Dimecres", "Dijous", "Divendres"], hour_names,
            lambda: {
                i for c in self._engine.validate()
                if self._conflict_key(c) not in baseline_keys for i in (c.activities or [])
            },
        )

        def conflicts_to_move() -> List[Activity]:
            new_conflicts = [
                conflict for conflict in self._engine.validate()
                if self._conflict_key(conflict) not in baseline_keys
            ]
            ids = {
                activity_id
                for conflict in new_conflicts
                for activity_id in (conflict.activities or [])
                if activity_id != target.id
            }
            return [
                item for item in activities
                if item.id in ids and item.id not in locked_ids and not getattr(item, "fixed", False)
            ]

        def candidate_starts(item: Activity) -> List[tuple[str, str]]:
            hour_names, hour_index = self._half_hour_grid()
            target_index = hour_index.get(start, 0)
            preferred_indices = list(range(target_index - 1, -1, -1)) + list(range(target_index + 1, len(hour_names)))
            preferred = [hour_names[index] for index in preferred_indices]
            # Les classes desplaçades per fer lloc no canvien mai de dia.
            return [(item.day, candidate_start) for candidate_start in preferred + [start]]

        def search(depth: int = 0) -> bool:
            blockers = conflicts_to_move()
            if not blockers:
                return not any(
                    self._conflict_key(conflict) not in baseline_keys
                    for conflict in self._engine.validate()
                )
            if depth >= len(activities):
                return False

            blocker = blockers[0]
            original = (blocker.day, blocker.start)
            blocker_links = [
                (partner, offset)
                for partner, offset in linked_partners(activities, blocker, hour_names, consecutive_pairs)
                if partner.id != target.id and partner.id not in locked_ids and not getattr(partner, "fixed", False)
            ]
            for candidate_day, candidate_start in candidate_starts(blocker):
                if (candidate_day, candidate_start) == original:
                    continue
                state_key = (blocker.id, candidate_day, candidate_start, depth)
                if state_key in visited:
                    continue
                visited.add(state_key)
                blocker.day = candidate_day
                blocker.start = candidate_start
                partners_before = move_linked(blocker_links, candidate_day, candidate_start, hour_names)
                if search(depth + 1):
                    return True
                blocker.day, blocker.start = original
                for partner, _offset in blocker_links:
                    if partner.id in partners_before:
                        partner.day, partner.start = partners_before[partner.id]
            return False

        def keys(items):
            return {self._conflict_key(conflict) for conflict in self._engine.validate()}

        def all_blockers():
            ids = {
                i for c in self._engine.validate() if self._conflict_key(c) not in baseline_keys
                for i in (c.activities or [])
            }
            return [a for a in activities if a.id in ids and a.id != target.id and a.id not in locked_ids]

        blocking = all_blockers()
        swapped = False
        found = search()
        if not found and not any(getattr(b, "fixed", False) for b in blocking):
            swapped = swap_into(
                activities, target, *original_positions[target.id], blocking, hour_names, keys, baseline_keys
            )
        if not found and not swapped:
            for item in activities:
                item.day, item.start = original_positions[item.id]
            return {
                "ok": False,
                "error": "reflow_failed",
                "detail": blocked_message(blocking),
                **self.state(),
            }

        self._persist_active_schedule(clear_proposal=False)
        missing = self.assign_teacher_lunch_breaks({activity_id, *locked_ids, *(b.id for b in blocking if swapped)}, only_moved=True)["skipped_no_slot"]
        self._clear_stale_group_breaks()
        return {"ok": True, "missing_lunches": missing, **self.state()}

    def add_manual_activity(
        self,
        subject: str,
        day: str,
        start: str,
        duration: int = 1,
        teacher: str = "",
        group: str = "",
        room: str = "",
    ) -> Dict[str, Any]:
        """Afegeix una activitat manual a l'horari actiu (p.ex. un descans
        d'estudiants o una hora de coordinació d'un professor) sense passar
        pel generador. Es valida que no introdueixi cap conflicte nou."""
        self._ensure_active_schedule_from_proposal()
        existing_ids = [item.id for item in self._engine.state.all()]
        new_id = (max(existing_ids) + 1) if existing_ids else 1

        new_activity = Activity(
            id=new_id,
            teacher=teacher,
            subject=subject,
            group=group,
            room=room,
            day=day,
            start=start,
            duration=duration,
        )

        baseline_conflicts = self._engine.validate()
        baseline_keys = {self._conflict_key(conflict) for conflict in baseline_conflicts}

        self._engine.state.add(new_activity)

        conflicts = self._engine.validate()
        new_conflicts = [
            conflict for conflict in conflicts if self._conflict_key(conflict) not in baseline_keys
        ]

        if new_conflicts:
            self._engine.state.remove(new_activity)
            return {
                "ok": False,
                "error": "validation_failed",
                "conflicts": serialize_conflicts(new_conflicts),
                **self.state(conflicts=baseline_conflicts),
            }

        self._persist_active_schedule(clear_proposal=False)
        return {
            "ok": True,
            "activity": serialize_activity(new_activity),
            **self.state(),
        }

    def remove_activity(self, activity_id: int) -> Dict[str, Any]:
        self._ensure_active_schedule_from_proposal()
        activity = next((item for item in self._engine.state.all() if item.id == activity_id), None)
        if activity is None:
            return {
                "ok": False,
                "error": "activity_not_found",
                **self.state(),
            }

        self._engine.state.remove(activity)
        self._persist_active_schedule(clear_proposal=False)
        return {
            "ok": True,
            **self.state(),
        }

    _MORNING_BREAK_GROUPS = {"1r apgi", "2n apgi", "pfi", "1r com", "2n com"}
    _AFTERNOON_BREAK_GROUPS = {"comú", "gp", "gi"}
    _DAY_ALIASES = {
        "dilluns": "monday",
        "dimarts": "tuesday",
        "dimecres": "wednesday",
        "dijous": "thursday",
        "divendres": "friday",
        "monday": "monday",
        "tuesday": "tuesday",
        "wednesday": "wednesday",
        "thursday": "thursday",
        "friday": "friday",
    }

    @staticmethod
    def _norm_name(value: str) -> str:
        return (value or "").strip().lower()

    @classmethod
    def _day_key(cls, value: str) -> str:
        normalized = (value or "").strip().lower()
        return cls._DAY_ALIASES.get(normalized, normalized)

    @classmethod
    def _same_day(cls, first: str, second: str) -> bool:
        return cls._day_key(first) == cls._day_key(second)

    @classmethod
    def _slot_matches_day(cls, slot_label: str, day: str) -> bool:
        label = str(slot_label or "")
        slot_day, _, _ = label.partition(" ")
        return bool(slot_day) and cls._same_day(slot_day, day)

    def _get_group_restriction(self, group: str) -> Dict[str, Any]:
        if self._academic_data_repo is None:
            return {"group": group}

        target = self._norm_name(group)
        for restriction in self._academic_data_repo.list_group_restrictions():
            if self._norm_name(restriction.get("group", "")) == target:
                restriction = dict(restriction)
                seen = set()
                slots = []
                for slot in restriction.get("break_slots") or []:
                    slot_text = str(slot).strip()
                    slot_day = slot_text.rsplit(" ", 1)[0].strip().casefold()
                    if not slot_text or not slot_day or slot_day in seen:
                        continue
                    seen.add(slot_day)
                    slots.append(slot_text)
                restriction["break_slots"] = slots
                restriction["break_days"] = list(dict.fromkeys(
                    str(day).strip()
                    for day in (restriction.get("break_days") or [])
                    if str(day).strip()
                ))
                return restriction
        return {"group": group}

    def _save_group_restriction(self, restriction: Dict[str, Any]) -> None:
        if self._academic_data_repo is None:
            return
        self._academic_data_repo.upsert_group_restriction(restriction)

    def _clear_stale_group_breaks(self, only_group: Optional[str] = None) -> int:
        """Elimina els descansos desats (`break_days`/`break_slots`) que ja no
        són un forat real: si l'horari s'ha regenerat o mogut i la franja del
        descans queda ocupada per una classe del grup (o d'un grup compartit,
        p.ex. "GI, GP"), el descans és obsolet. Es desa només el marcador;
        després, activar-lo de nou obre el forat desplaçant les classes, de
        manera que un descans mai no comparteix franja amb una assignatura.
        Retorna quants descansos obsolets s'han eliminat."""
        if self._academic_data_repo is None:
            return 0

        _, hour_index = self._half_hour_grid()
        activities = [
            item for item in self._engine.state.all()
            if (item.subject or "").strip().lower() != "descans"
        ]
        removed = 0

        for restriction in self._academic_data_repo.list_group_restrictions():
            group = restriction.get("group") or ""
            if only_group is not None and self._norm_name(group) != self._norm_name(only_group):
                continue
            break_slots = list(restriction.get("break_slots") or [])
            if not break_slots:
                continue

            restriction_groups = {name.casefold() for name in (group_names(group) or [group])}
            kept_slots: List[str] = []
            stale_days: List[str] = []
            seen_slots: set = set()
            for slot in break_slots:
                slot_day, _, slot_start = str(slot).partition(" ")
                slot_day_key = slot_day.strip().casefold()
                if not slot_day_key or slot_day_key in seen_slots:
                    continue
                seen_slots.add(slot_day_key)
                break_idx = hour_index.get(slot_start, None)
                overlapped = break_idx is not None and any(
                    self._same_day(item.day, slot_day)
                    and restriction_groups & {name.casefold() for name in (group_names(item.group) or [item.group or ""])}
                    and 0 <= hour_index.get(item.start, -1) <= break_idx
                    < hour_index.get(item.start, -1) + max(int(getattr(item, "duration", 1) or 1), 1)
                    for item in activities
                )
                if overlapped:
                    stale_days.append(slot_day)
                else:
                    kept_slots.append(slot)

            normalized_changed = len(kept_slots) != len(break_slots)
            if not stale_days and not normalized_changed:
                continue

            updated = dict(restriction)
            updated["break_slots"] = kept_slots
            updated["break_days"] = [
                day for day in (restriction.get("break_days") or [])
                if not any(self._same_day(day, stale_day) for stale_day in stale_days)
            ]
            self._save_group_restriction(updated)
            removed += len(stale_days)

        return removed

    def auto_place_breaks(self) -> Dict[str, Any]:
        """Afegeix automàticament un descans de 30 min a cada dia amb classes
        de cada grup, si encara no en té cap. Pensat per cridar-se just
        després de generar/acceptar un horari nou. No sobreescriu cap
        descans ja actiu i, si un dia concret no té cap forat lliure dins la
        finestra permesa, simplement no s'hi afegeix (sense avisar d'error:
        es limita a informar-ho al resultat)."""
        self._ensure_active_schedule_from_proposal()
        self._clear_stale_group_breaks()

        groups_and_days: set = set()
        for activity in self._engine.state.all():
            group = getattr(activity, "group", None)
            day = getattr(activity, "day", None)
            if group and day:
                groups_and_days.add((group, day))

        added: List[Dict[str, str]] = []
        skipped: List[Dict[str, str]] = []

        for group, day in sorted(groups_and_days):
            restriction = self._get_group_restriction(group)
            break_days = restriction.get("break_days") or []
            if any(self._same_day(stored_day, day) for stored_day in break_days):
                continue  # ja te descans aquell dia, no el toquem

            result = self.toggle_group_break(group, day)
            if result.get("ok") and result.get("active"):
                added.append({"group": group, "day": day})
            else:
                skipped.append({"group": group, "day": day, "reason": result.get("detail") or result.get("error") or ""})

        return {"ok": True, "added": added, "skipped": skipped, **self.state()}

    def toggle_group_break(self, group: str, day: str) -> Dict[str, Any]:
        """Si hi ha una proposta a la vista, el descans s'aplica a la proposta
        (és el que després es mou i s'accepta); si no, a l'horari actiu."""
        snapshot = self._working_timetable_repo.load_snapshot()
        if snapshot.current_proposal is None:
            return self._toggle_group_break(group, day)

        engine = SchedulerEngine()
        engine.configuration_provider = self._engine.configuration_provider
        schedule = Schedule()
        for item in snapshot.current_proposal.get("activities", []):
            schedule.add(Activity(**item))
        engine.load(schedule)
        view = LiveScheduleUseCases(engine, _MemoryRepo(), self._academic_data_repo)
        view.scheduler = getattr(self, "scheduler", None)
        result = view._toggle_group_break(group, day)

        if result.get("ok"):
            snapshot.current_proposal["activities"] = [serialize_activity(a) for a in engine.state.all()]
            self._working_timetable_repo.save_snapshot(snapshot)
        return {**result, **self.state()}

    def _toggle_group_break(self, group: str, day: str) -> Dict[str, Any]:
        """Activa/desactiva un descans de 30 min com a buit de calendari
        (restricció flexible), sense crear cap activitat "Descans".

        En activar-lo, obre un forat real desplaçant la cadena necessària
        d'activitats; en desactivar-lo, compacta les classes posteriors.
        El dia actiu i la franja s'emmagatzemen a la restricció del grup
        (`break_days` i `break_slots`)."""
        self._ensure_active_schedule_from_proposal()
        self._clear_stale_group_breaks(only_group=group)
        hour_names, hour_index = self._half_hour_grid()
        target_group = self._norm_name(group)

        restriction = self._get_group_restriction(group)
        break_days = list(restriction.get("break_days") or [])
        break_slots = list(restriction.get("break_slots") or [])

        active_slot_label = next((slot for slot in break_slots if self._slot_matches_day(str(slot), day)), None)
        is_active = any(self._same_day(stored_day, day) for stored_day in break_days)

        if is_active:
            removed_idx = None
            if active_slot_label:
                _, _, start_label = str(active_slot_label).partition(" ")
                removed_idx = hour_index.get(start_label, None)

            # Neteja de compatibilitat: si encara hi havia un "Descans"
            # antic al calendari, s'elimina en desactivar.
            legacy_breaks = [
                item for item in self._engine.state.all()
                if self._norm_name(item.group) == target_group
                and item.day == day
                and (item.subject or "").strip().lower() == "descans"
            ]
            for legacy in legacy_breaks:
                self._engine.state.remove(legacy)
                if removed_idx is None:
                    removed_idx = hour_index.get(legacy.start, None)

            break_days = [value for value in break_days if not self._same_day(value, day)]
            break_slots = [slot for slot in break_slots if not self._slot_matches_day(str(slot), day)]

            # El descans ja no ocupa la franja: es desa abans de compactar, perquè
            # les classes posteriors puguin pujar-hi sense que el validador les
            # rebutgi per trepitjar-lo.
            restriction["group"] = restriction.get("group") or group
            restriction["break_days"] = break_days
            restriction["break_slots"] = break_slots
            self._save_group_restriction(restriction)

            if removed_idx is not None:
                # Només compactem si realment hi havia un forat físic obert
                # en aquesta franja (mode "gap"). Si la franja estava
                # ocupada per una classe (mode "marker_only"), no movem res.
                has_activity_at_removed_idx = any(
                    self._norm_name(item.group) == target_group
                    and item.day == day
                    and (item.subject or "").strip().lower() != "descans"
                    and hour_index.get(item.start, -1) == removed_idx
                    for item in self._engine.state.all()
                )
                if has_activity_at_removed_idx:
                    removed_idx = None

            if removed_idx is not None:
                later_items = sorted(
                    (
                        item
                        for item in self._engine.state.all()
                        if self._norm_name(item.group) == target_group
                        and item.day == day
                        and hour_index.get(item.start, -1) > removed_idx
                    ),
                    key=lambda item: hour_index.get(item.start, -1),
                )
                for item in later_items:
                    idx = hour_index.get(item.start, -1)
                    if idx <= 0:
                        continue
                    result = self.move(item.id, item.day, hour_names[idx - 1])
                    if not result.get("ok"):
                        break

            restriction["group"] = restriction.get("group") or group
            restriction["break_days"] = break_days
            restriction["break_slots"] = break_slots
            self._save_group_restriction(restriction)
            self._persist_active_schedule(clear_proposal=False)
            return {"ok": True, "active": False, "break_days": break_days, **self.state()}

        day_activities = [
            item for item in self._engine.state.all()
            if self._norm_name(item.group) == target_group and self._same_day(item.day, day)
            and (item.subject or "").strip().lower() != "descans"
        ]
        if not day_activities:
            known_groups = sorted(
                {
                    item.group
                    for item in self._engine.state.all()
                    if self._same_day(item.day, day) and item.group
                }
            )
            return {
                "ok": False,
                "error": "no_free_slot",
                "detail": f"cap classe aquell dia per aquest grup (grups amb classe {day}: {known_groups})",
                "active": False,
                **self.state(),
            }

        exceptions = set()
        if self._academic_data_repo is not None:
            group_restriction_entry = next(
                (
                    r for r in self._academic_data_repo.list_group_restrictions()
                    if self._norm_name(r.get("group")) == target_group
                ),
                None,
            )
            if group_restriction_entry:
                exceptions = set(group_restriction_entry.get("exception_slots") or [])

        span_activities = [item for item in day_activities if f"{item.day} {item.start}" not in exceptions] or day_activities

        start_indices = [hour_index.get(item.start, -1) for item in span_activities]
        end_indices = [hour_index.get(item.start, -1) + item.duration for item in span_activities]
        if -1 in start_indices:
            bad_starts = [item.start for item in span_activities if hour_index.get(item.start, -1) == -1]
            return {"ok": False, "error": "no_free_slot", "detail": f"hora no reconeguda: {bad_starts}", "active": False, **self.state()}

        day_start_idx = min(start_indices)
        day_end_idx = max(end_indices)

        window_start_idx = day_start_idx + 2  # 1h després de començar
        window_end_idx = day_end_idx - 3  # 1h30 abans d'acabar

        midday_idx = hour_index.get("14:00")
        if midday_idx is not None:
            if target_group in self._MORNING_BREAK_GROUPS:
                window_end_idx = min(window_end_idx, midday_idx - 1)
            elif target_group in self._AFTERNOON_BREAK_GROUPS:
                window_start_idx = max(window_start_idx, midday_idx)

        if window_start_idx > window_end_idx or window_start_idx >= len(hour_names):
            return {
                "ok": False,
                "error": "no_free_slot",
                "detail": (
                    f"classes de {hour_names[day_start_idx]} a {hour_names[day_end_idx - 1] if day_end_idx - 1 < len(hour_names) else '?'} "
                    f"({(day_end_idx - day_start_idx) * 0.5}h seguides): no hi cap un descans dins la finestra permesa "
                    "(1h després de començar, 1h30 abans d'acabar)"
                ),
                "active": False,
                **self.state(),
            }

        original_starts = {item.id: item.start for item in day_activities}

        def span(item):
            first = hour_index.get(item.start, -1)
            return first, first + max(int(getattr(item, "duration", 1) or 1), 1)

        occupied_slots = {slot for item in day_activities for slot in range(*span(item))}
        baseline_keys = {self._conflict_key(conflict) for conflict in self._engine.validate()}
        rejected: List[Any] = []

        def try_shift(items, delta) -> bool:
            """Mou la cadena sencera mitja hora; la desfà si no és possible."""
            if not items or any(getattr(item, "fixed", False) for item in items):
                return False
            if any(span(i)[0] + delta < 0 or span(i)[1] + delta > len(hour_names) for i in items):
                return False
            original = [(item, item.start) for item in items]
            for item in items:
                item.start = hour_names[span(item)[0] + delta]
            new_conflicts = [c for c in self._engine.validate() if self._conflict_key(c) not in baseline_keys]
            if new_conflicts:
                rejected[:] = new_conflicts
                for item, start in original:
                    item.start = start
                return False
            return True

        def chain(edge, side):
            """Classes seguides que acaben (side=1) o comencen (side=0) a `edge`."""
            found, edges = [], {edge}
            ordered = sorted(day_activities, key=lambda i: span(i)[side], reverse=side == 1)
            for item in ordered:
                if span(item)[side] in edges:
                    found.append(item)
                    edges.add(span(item)[1 - side])
            return found

        def splits_a_class(edge):
            return any(span(item)[0] < edge < span(item)[1] for item in day_activities)

        # 1) Un forat que ja hi és: no es mou res.
        insertion_idx = next(
            (i for i in range(window_start_idx, window_end_idx + 1) if i not in occupied_slots), None
        )
        # 2) Avançar mitja hora les classes d'abans: el final del dia no canvia.
        if insertion_idx is None:
            for edge in range(max(window_start_idx, day_start_idx + 2), window_end_idx + 2):
                if not splits_a_class(edge) and try_shift(chain(edge, 1), -1):
                    insertion_idx = edge - 1
                    break
        # 3) Només si no es pot avançar, endarrerir les de després.
        if insertion_idx is None:
            for edge in range(window_start_idx, window_end_idx + 1):
                if not splits_a_class(edge) and try_shift(chain(edge, 0), 1):
                    insertion_idx = edge
                    break

        if insertion_idx is None:
            return {
                "ok": False,
                "error": "no_free_slot",
                "detail": "no es pot obrir el forat sense moure classes fixes o crear conflictes",
                "active": False,
                **self.state(conflicts=rejected),
            }

        chosen_start = hour_names[insertion_idx]

        chosen_end_idx = insertion_idx + 1
        overlaps_break = any(
            self._norm_name(item.group) == target_group
            and self._same_day(item.day, day)
            and (item.subject or "").strip().lower() != "descans"
            and hour_index.get(item.start, -1) < chosen_end_idx
            and hour_index.get(item.start, -1) + max(int(getattr(item, "duration", 1) or 1), 1) > insertion_idx
            for item in self._engine.state.all()
        )
        if overlaps_break:
            for item in day_activities:
                item.start = original_starts[item.id]
            return {
                "ok": False,
                "error": "no_free_slot",
                "detail": "no es pot obrir el forat sense compartir-lo amb una assignatura",
                "active": False,
                **self.state(),
            }

        restriction["group"] = restriction.get("group") or group
        restriction["break_days"] = sorted({*break_days, day})
        break_slots = [slot for slot in break_slots if not self._slot_matches_day(str(slot), day)]
        break_slots.append(f"{day} {chosen_start}")
        restriction["break_slots"] = break_slots
        self._save_group_restriction(restriction)

        self._persist_active_schedule(clear_proposal=False)
        return {"ok": True, "active": True, "break_days": restriction["break_days"], **self.state()}

    _LUNCH_WINDOW_STARTS = ["12:00", "12:30", "13:00", "13:30", "14:00", "14:30", "15:00"]
    _LUNCH_MORNING_BEFORE = "12:00"
    _LUNCH_AFTERNOON_FROM = "16:00"

    def assign_teacher_lunch_breaks(self, locked_ids=(), only_moved=False) -> Dict[str, Any]:
        """Assegura el dinar de qui l'ha de tenir (vegeu `services.lunch`)."""
        self._ensure_active_schedule_from_proposal()
        activities = list(self._engine.state.all())
        known = {item.id for item in activities}
        before = {item.id: item.start for item in activities}
        hour_names, _hour_index = self._half_hour_grid()

        def conflict_keys(items):
            schedule = Schedule()
            for item in items:
                schedule.add(item)
            # validate(schedule) no hi posa les restriccions tot sol.
            if self._engine.configuration_provider is not None:
                schedule.configuration = self._engine.configuration_provider()
            return {self._conflict_key(c) for c in self._engine.validate(schedule)}

        # La classe que s'acaba de moure a mà no s'ha de tornar a moure.
        locked = [a for a in activities if a.id in locked_ids and not getattr(a, "fixed", False)]
        for item in locked:
            item.fixed = True
        try:
            # Després d'un moviment només es toca el professorat del que s'ha mogut.
            only = affected_days(activities, set(locked_ids)) if only_moved else None
            missing = ensure_lunches(activities, hour_names, conflict_keys, self._consecutive_pairs(), only)
        finally:
            for item in locked:
                item.fixed = False
        current = {item.id for item in activities}
        for item in list(self._engine.state.all()):
            if item.id not in current:
                self._engine.state.remove(item)
        added = [item for item in activities if item.id not in known]
        for item in added:
            self._engine.state.add(item)
        if added or any(item.start != before.get(item.id, item.start) for item in activities):
            self._persist_active_schedule(clear_proposal=False)

        return {
            "ok": True,
            "added": [{"teacher": a.teacher, "day": a.day, "start": a.start} for a in added],
            "skipped_no_slot": [{"teacher": t, "day": d} for t, d in missing],
            **self.state(),
        }

    # ---------------------------------------------------------------
    # Compactació 1Q/2Q: unir en una mateixa franja les assignatures
    # "bessones" d'un mateix grup pare (a la interfície es pinten 1Q a
    # l'esquerra i 2Q a la dreta quan comparteixen casella).
    # ---------------------------------------------------------------

    @staticmethod
    def _match_quarter_pairs(ones: List[Activity], twos: List[Activity]) -> List[tuple]:
        """Aparella cada activitat marcada 1Q amb una de 2Q del mateix grup
        pare (mai 1Q amb 1Q ni 2Q amb 2Q). Quan un grup té més d'una parella
        possible, prioritza les combinacions on coincideix el professor; la
        resta s'aparellen en l'ordre en què apareixen com a darrer recurs,
        perquè cap activitat 1Q o 2Q es quedi sense parella si n'hi ha una
        de disponible. L'ordre retornat és sempre (activitat_1Q, activitat_2Q)."""
        remaining_ones = list(ones)
        remaining_twos = list(twos)
        pairs: List[tuple] = []

        for one in list(remaining_ones):
            match = next(
                (two for two in remaining_twos if (one.teacher or "").strip() and one.teacher == two.teacher),
                None,
            )
            if match is not None:
                pairs.append((one, match))
                remaining_ones.remove(one)
                remaining_twos.remove(match)

        for one, two in zip(remaining_ones, remaining_twos):
            pairs.append((one, two))

        return pairs

    # ---------------------------------------------------------------
    # Reunió/Coordinació fixes (dimecres) + repartiment automàtic de les
    # hores de centre i coordinació restants de cada professor.
    # ---------------------------------------------------------------

    _DAY_ORDER = ["Dilluns", "Dimarts", "Dimecres", "Dijous", "Divendres"]
    _FIXED_MEETING_DAY = FIXED_MEETING_DAY
    _FIXED_MEETING_BLOCKS = list(FIXED_MEETING_BLOCKS)  # 1h cadascun
    _FIXED_BLOCK_START = "14:00"
    _MAX_DAILY_BLOCKS = 24  # 12h * 2 blocs de 30 min
    def _allows_split_shift(self, teacher: str) -> bool:
        """Jornada partida (camp de Dades acadèmiques): pot anar a casa entre
        matí i tarda. Als altres, els forats del dia s'omplen amb hores de
        centre/coordinació."""
        if self._academic_data_repo is None:
            return False
        return str(teacher or "").strip().casefold() in split_shift_teacher_names(
            self._academic_data_repo.list_teachers()
        )

    @staticmethod
    def _half_hour_grid() -> tuple[List[str], Dict[str, int]]:
        hour_names = []
        hour = 8 * 60
        while hour <= 21 * 60:
            hour_names.append(f"{hour // 60}:{hour % 60:02d}")
            hour += 30
        return hour_names, {name: index for index, name in enumerate(hour_names)}

    @staticmethod
    def _to_hours(value: Any) -> float:
        if value in (None, ""):
            return 0.0
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    def _place_extra_hours_for_teacher(
        self,
        teacher: str,
        subject: str,
        blocks_needed: int,
        hour_names: List[str],
        hour_index: Dict[str, int],
        group: str = "",
        allow_new_attendance_days: bool = False,
    ) -> tuple:
        """Col·loca `blocks_needed` blocs de 30 min per a `teacher` com a
        `subject`: primer tanca els forats interns, reservant exactament una
        hora de dinar quan el dia inclou matí i tarda; després enganxa la resta
        a les activitats existents. No supera les 12h/dia (_MAX_DAILY_BLOCKS)
        si és evitable. Si no hi caben enlloc, ho marca com a conflicte."""
        added: List[Dict[str, Any]] = []
        exceeded: List[Dict[str, Any]] = []

        self._engine.validate()
        configuration = getattr(self._engine.state, "configuration", None) or {}
        teacher_days = [
            day for day in self._DAY_ORDER
            if any(
                teacher.casefold() == str(name).strip().casefold()
                for a in self._engine.state.all()
                if a.day == day
                for name in teacher_names(a.teacher)
            )
        ]

        def day_activities(day: str) -> List[Activity]:
            return sorted(
                (
                    a for a in self._engine.state.all()
                    if a.day == day and any(
                        teacher.casefold() == str(name).strip().casefold()
                        for name in teacher_names(a.teacher)
                    )
                ),
                key=lambda a: hour_index.get(a.start, -1),
            )

        lunch_from = hour_index.get(self._LUNCH_MORNING_BEFORE, 0)
        lunch_to = hour_index.get(self._LUNCH_AFTERNOON_FROM, len(hour_names))
        day_indices = {
            str(name).casefold(): index
            for index, name in enumerate(configuration.get("day_names") or self._DAY_ORDER)
        }
        blocked_slots = set()
        for (kind, name), slots in (configuration.get("blocked_slots") or {}).items():
            if (
                kind == "teacher"
                and teacher.casefold() == str(name).strip().casefold()
            ):
                blocked_slots.update(slots)

        def lunch_slots(day: str, activities: List[Activity]) -> set:
            explicit_lunch = [
                activity for activity in activities
                if (activity.subject or "").strip().casefold() == "dinar"
            ]
            if explicit_lunch:
                return {
                    period
                    for activity in explicit_lunch
                    for period in range(
                        hour_index.get(activity.start, -1),
                        hour_index.get(activity.start, -1) + max(int(activity.duration or 1), 1),
                    )
                    if lunch_from <= period < lunch_to
                }

            intervals = [
                (hour_index.get(activity.start, -1),
                 hour_index.get(activity.start, -1) + max(int(activity.duration or 1), 1))
                for activity in activities
                if hour_index.get(activity.start, -1) >= 0
            ]
            if not any(start < lunch_from for start, _end in intervals):
                return set()
            if not any(end >= lunch_to for _start, end in intervals):
                return set()
            occupied = {
                period
                for start, end in intervals
                for period in range(start, end)
            }
            return next(
                (
                    {start, start + 1}
                    for start in range(lunch_from, lunch_to - 1)
                    if start not in occupied and start + 1 not in occupied
                ),
                set(),
            )

        # Omple primer els forats interns; els blocs reservats per dinar i els
        # períodes no disponibles no es consideren forats laborables.
        gaps = []
        free_by_day = {}
        for day in teacher_days:
            activities = day_activities(day)
            used_blocks = sum(a.duration for a in activities)
            free_by_day[day] = max(0, self._MAX_DAILY_BLOCKS - used_blocks)
            reserved_lunch = lunch_slots(day, activities)
            day_index = day_indices.get(day.casefold())
            if self._allows_split_shift(teacher):
                continue  # jornada partida permesa: els seus forats no s'omplen
            for previous, following in zip(activities, activities[1:]):
                gap_start = hour_index.get(previous.start, -1) + previous.duration
                gap_end = hour_index.get(following.start, -1)
                if gap_start < 0 or gap_end <= gap_start:
                    continue
                run_start = None
                for period in range(gap_start, gap_end + 1):
                    unavailable = (
                        day_index is not None
                        and (day_index, period) in blocked_slots
                    )
                    is_free = (
                        period < gap_end
                        and period not in reserved_lunch
                        and not unavailable
                    )
                    if is_free and run_start is None:
                        run_start = period
                    elif not is_free and run_start is not None:
                        gaps.append((period - run_start, teacher_days.index(day), run_start, day))
                        run_start = None

        for fill, _day_order, gap_start, day in sorted(
            gaps, key=lambda gap: (-gap[0], gap[1], gap[2])
        ):
            if blocks_needed <= 0:
                break
            fill = min(fill, blocks_needed, free_by_day[day])
            if fill <= 0:
                continue
            result = self.add_manual_activity(
                subject=subject, day=day, start=hour_names[gap_start],
                duration=fill, teacher=teacher, group=group,
            )
            if result.get("ok"):
                added.append({
                    "teacher": teacher, "day": day, "start": hour_names[gap_start],
                    "duration": fill, "subject": subject, "group": group,
                })
                blocks_needed -= fill
                free_by_day[day] -= fill

        days_without_edge_slot = set()
        while blocks_needed > 0:
            candidates = []
            for day in teacher_days:
                if day in days_without_edge_slot:
                    continue
                activities = day_activities(day)
                if not activities:
                    continue
                used_blocks = sum(a.duration for a in activities)
                free_blocks = self._MAX_DAILY_BLOCKS - used_blocks
                if free_blocks > 0:
                    candidates.append((used_blocks, teacher_days.index(day), day, free_blocks, activities))
            if not candidates:
                break

            total_blocks = sum(item[0] for item in candidates) + blocks_needed
            target_blocks = (total_blocks + len(candidates) - 1) // len(candidates)
            used_blocks, _day_order, day, free_blocks, activities = min(candidates)
            balanced_chunk = max(1, target_blocks - used_blocks)
            chunk = min(
                blocks_needed,
                free_blocks,
                blocks_needed if subject == "Tutoria" else balanced_chunk,
            )
            first_start = hour_index.get(activities[0].start, -1)
            last_end = hour_index.get(activities[-1].start, -1) + activities[-1].duration
            edge_options = (
                (last_end, chunk, False),
                (first_start, chunk, True),
            )
            placed = False
            for edge, capacity, before in edge_options:
                if edge < 0:
                    continue
                capacity = min(capacity, edge if before else len(hour_names) - edge)
                for place_blocks in range(capacity, 0, -1):
                    start_idx = edge - place_blocks if before else edge
                    start_name = hour_names[start_idx]
                    result = self.add_manual_activity(
                        subject=subject, day=day, start=start_name,
                        duration=place_blocks, teacher=teacher, group=group,
                    )
                    if not result.get("ok"):
                        continue
                    added.append({
                        "teacher": teacher, "day": day, "start": start_name,
                        "duration": place_blocks, "subject": subject, "group": group,
                    })
                    blocks_needed -= place_blocks
                    placed = True
                    break
                if placed:
                    break
            if not placed:
                days_without_edge_slot.add(day)

        if blocks_needed > 0 and allow_new_attendance_days:
            attempted_days = set()
            while blocks_needed > 0:
                baseline_conflicts = self._engine.validate()
                configuration = getattr(self._engine.state, "configuration", None) or {}
                current_activities = self._engine.state.all()
                current_teacher_days = {
                    activity.day
                    for activity in current_activities
                    if teacher.casefold() in {
                        item.strip().casefold() for item in teacher_names(activity.teacher)
                    }
                }

                attendance_limits = configuration.get("teacher_max_attendance_days_constraints") or {}
                try:
                    max_attendance_days = int(attendance_limits.get(teacher.strip().casefold()))
                except (TypeError, ValueError):
                    max_attendance_days = 0
                if max_attendance_days > 0 and len(current_teacher_days) >= max_attendance_days:
                    break

                day_order = configuration.get("day_names") or self._DAY_ORDER
                candidates = [
                    day for day in day_order
                    if day not in current_teacher_days and day not in attempted_days
                ]
                if not candidates:
                    break

                center_subjects = {"hores de centre", "coordinació"}
                day = min(
                    candidates,
                    key=lambda candidate_day: (
                        sum(
                            activity.duration
                            for activity in current_activities
                            if activity.day == candidate_day
                            and (activity.subject or "").strip().casefold() in center_subjects
                        ),
                        day_order.index(candidate_day),
                    ),
                )
                attempted_days.add(day)

                day_indices = {name: index for index, name in enumerate(day_order)}
                blocked_for_teacher = set()
                for (kind, name), slots in (configuration.get("blocked_slots") or {}).items():
                    if kind == "teacher" and str(name).strip().casefold() == teacher.strip().casefold():
                        blocked_for_teacher.update(slots)

                place_blocks = min(blocks_needed, self._MAX_DAILY_BLOCKS)
                lunch_start = hour_index.get("12:00")
                lunch_resume = hour_index.get("13:00")
                lunch_window_end = hour_index.get(self._LUNCH_AFTERNOON_FROM, lunch_start or 0)
                day_index = day_indices.get(day)
                baseline_keys = {self._conflict_key(conflict) for conflict in baseline_conflicts}
                selected_plan = None

                for start_index in range(len(hour_names)):
                    if (
                        place_blocks > 8
                        and lunch_start is not None
                        and lunch_start <= start_index < lunch_window_end
                    ):
                        continue

                    candidate_needs_lunch = (
                        lunch_start is not None
                        and start_index < lunch_start
                        and start_index + place_blocks >= lunch_window_end
                    )
                    if candidate_needs_lunch and (
                        lunch_start is not None
                        and lunch_resume is not None
                        and start_index < lunch_start < start_index + place_blocks
                    ):
                        before_lunch = lunch_start - start_index
                        plan = [
                            (start_index, before_lunch),
                            (lunch_resume, place_blocks - before_lunch),
                        ]
                    else:
                        plan = [(start_index, place_blocks)]

                    if any(start + duration > len(hour_names) for start, duration in plan):
                        continue
                    if day_index is not None and any(
                        (day_index, period) in blocked_for_teacher
                        for start, duration in plan
                        for period in range(start, start + duration)
                    ):
                        continue

                    candidate_schedule = Schedule()
                    for activity in current_activities:
                        candidate_schedule.add(activity)
                    candidate_schedule.configuration = configuration
                    next_id = max((activity.id for activity in current_activities), default=0) + 1
                    for offset, (start, duration) in enumerate(plan):
                        candidate_schedule.add(Activity(
                            id=next_id + offset,
                            teacher=teacher,
                            subject=subject,
                            group=group,
                            room="",
                            day=day,
                            start=hour_names[start],
                            duration=duration,
                        ))
                    candidate_conflicts = self._engine.validate(candidate_schedule)
                    if any(
                        self._conflict_key(conflict) not in baseline_keys
                        for conflict in candidate_conflicts
                    ):
                        continue

                    selected_plan = plan
                    break

                if selected_plan is None:
                    continue

                plan_added = []
                committed_ids = []
                for start, duration in selected_plan:
                    result = self.add_manual_activity(
                        subject=subject,
                        day=day,
                        start=hour_names[start],
                        duration=duration,
                        teacher=teacher,
                        group=group,
                    )
                    if not result.get("ok"):
                        for activity_id in committed_ids:
                            activity = next(
                                (item for item in self._engine.state.all() if item.id == activity_id),
                                None,
                            )
                            if activity is not None:
                                self._engine.state.remove(activity)
                        if committed_ids:
                            self._persist_active_schedule(clear_proposal=False)
                        plan_added = []
                        break
                    committed_ids.append(result["activity"]["id"])
                    plan_added.append({
                        "teacher": teacher,
                        "day": day,
                        "start": hour_names[start],
                        "duration": duration,
                        "subject": subject,
                        "group": group,
                    })

                if plan_added:
                    added.extend(plan_added)
                    blocks_needed -= sum(item["duration"] for item in plan_added)

        # Darrer recurs: conserva l'horari complet i deixa constància si cal
        # superar el límit diari per no descartar hores assignades.
        if blocks_needed > 0 and teacher_days:
            day = teacher_days[-1]
            activities = day_activities(day)
            if activities:
                last_end = hour_index.get(activities[-1].start, -1) + activities[-1].duration
                if 0 <= last_end < len(hour_names):
                    place_blocks = min(blocks_needed, len(hour_names) - last_end)
                    result = self.add_manual_activity(
                        subject=subject, day=day, start=hour_names[last_end],
                        duration=place_blocks, teacher=teacher, group=group,
                    )
                    if result.get("ok"):
                        added.append({
                            "teacher": teacher, "day": day, "start": hour_names[last_end],
                            "duration": place_blocks, "subject": subject, "group": group,
                        })
                        blocks_needed -= place_blocks
                        exceeded.append({
                            "teacher": teacher, "day": day, "subject": subject,
                            "extra_blocks": place_blocks,
                        })

        return blocks_needed, added, exceeded

    @staticmethod
    def _unavailable_labels(restriction: Dict[str, Any]) -> set:
        raw = restriction.get("unavailable_slots") if restriction else None
        if isinstance(raw, str):
            try:
                raw = ast.literal_eval(raw)
            except (ValueError, SyntaxError):
                raw = [raw]
        return {" ".join(str(item).split()).casefold() for item in (raw or [])}

    def _joint_meeting_coverage(self) -> Dict[str, float]:
        """Hores de coordinació que ja cobreixen les reunions conjuntes (p. ex.
        "Coordinació conjunta · Gràfic") a cadascun dels seus assistents: no
        s'han de tornar a assignar com a hores de coordinació soltes."""
        covered: Dict[str, float] = {}
        for activity in self._engine.state.all():
            if not is_joint_coordination_subject(activity.subject):
                continue
            hours = activity.duration / 2
            for name in teacher_names(activity.teacher):
                covered[name.casefold()] = covered.get(name.casefold(), 0.0) + hours
        return covered

    def _shared_coordination_groups(self) -> Dict[str, Dict[str, Any]]:
        """{clau: {name, members}} per a les coordinacions que comparteixen
        dos o més professors actius (mateix nom de coordinació i hores > 0)."""
        found: Dict[str, Dict[str, Any]] = {}
        for teacher in self._academic_data_repo.list_teachers():
            name = teacher.get("name")
            coordination = str(teacher.get("coordination_name") or "").strip()
            if not name or not coordination or not teacher.get("active", True):
                continue
            if self._to_hours(teacher.get("coordination_hours")) <= 0:
                continue
            entry = found.setdefault(coordination.casefold(), {"name": coordination, "members": []})
            entry["members"].append(teacher)
        return {key: entry for key, entry in found.items() if len(entry["members"]) >= 2}

    def _find_common_slot(
        self,
        members: List[str],
        blocks: int,
        hour_names: List[str],
        hour_index: Dict[str, int],
        restrictions: Dict[str, Dict[str, Any]],
        keep_free_wednesday: bool,
    ) -> Optional[tuple]:
        """Millor (dia, hora d'inici) on TOTS els membres són lliures, sense
        franges no disponibles, sense xocar amb el bloc fix de dimecres i
        sense superar el màxim d'hores diàries. Es prefereix enganxar-lo a
        les classes que ja tenen (cost = franges de distància) i, si un
        membre no hi té res aquell dia, es penalitza una mica."""
        activities = list(self._engine.state.all())
        unavailable = {name: self._unavailable_labels(restrictions.get(name, {})) for name in members}
        meeting_start = hour_index.get(self._FIXED_BLOCK_START, 0)
        meeting_end = meeting_start + 2 * len(self._FIXED_MEETING_BLOCKS)

        best = None
        for day_position, day in enumerate(self._DAY_ORDER):
            per_member: Dict[str, List[tuple]] = {}
            for member in members:
                per_member[member] = [
                    (hour_index.get(a.start, -1), hour_index.get(a.start, -1) + a.duration)
                    for a in activities
                    if member in teacher_names(a.teacher) and a.day == day and a.start in hour_index
                ]
            for start in range(0, len(hour_names) - blocks + 1):
                end = start + blocks
                if keep_free_wednesday and day == self._FIXED_MEETING_DAY and start < meeting_end and end > meeting_start:
                    continue
                labels = {f"{day} {hour_names[index]}".casefold() for index in range(start, end)}
                cost = 0
                valid = True
                for member in members:
                    intervals = per_member[member]
                    if labels & unavailable[member]:
                        valid = False
                        break
                    if any(a_start < end and start < a_end for a_start, a_end in intervals):
                        valid = False
                        break
                    if sum(a_end - a_start for a_start, a_end in intervals) + blocks > self._MAX_DAILY_BLOCKS:
                        valid = False
                        break
                    if intervals:
                        cost += min(abs(start - a_end) if a_end <= start else abs(a_start - end) for a_start, a_end in intervals)
                    else:
                        cost += 30
                if not valid:
                    continue
                key = (cost, day_position, start)
                if best is None or key < best[0]:
                    best = (key, day, hour_names[start])
        return (best[1], best[2]) if best else None

    def _place_shared_coordinations(
        self,
        hour_names: List[str],
        hour_index: Dict[str, int],
        restrictions: Dict[str, Dict[str, Any]],
        pre_covered: Optional[Dict[str, float]] = None,
    ) -> tuple:
        """Una coordinació amb el mateix nom a diversos professors (p.ex. ED)
        és UNA sola reunió: es col·loca a la mateixa franja per a tots, en
        lloc d'un bloc separat per a cadascú. La durada és la menor de les
        hores que li queden a cada membre. Retorna (afegides, hores ja
        cobertes per professor, no col·locades)."""
        added: List[Dict[str, Any]] = []
        covered: Dict[str, float] = {}
        skipped: List[Dict[str, Any]] = []

        for entry in self._shared_coordination_groups().values():
            subject = f"Coordinació {entry['name']}"
            member_names = [teacher["name"] for teacher in entry["members"]]

            existing = [a for a in self._engine.state.all() if (a.subject or "").strip().casefold() == subject.casefold()]
            if existing:
                hours = max(a.duration for a in existing) / 2
                for member in member_names:
                    covered[member.casefold()] = covered.get(member.casefold(), 0.0) + hours
                continue

            remaining = []
            for teacher in entry["members"]:
                restriction = restrictions.get(teacher["name"], {})
                fixed = 1.0 if restriction.get("weekly_coordination_active", True) else 0.0
                already = (pre_covered or {}).get(str(teacher["name"]).casefold(), 0.0)
                remaining.append(max(0.0, self._to_hours(teacher.get("coordination_hours")) - fixed - already))
            blocks = round(min(remaining) * 2)
            if blocks <= 0:
                continue

            keep_wednesday = any(
                restrictions.get(name, {}).get("weekly_meeting_active", True)
                or restrictions.get(name, {}).get("weekly_coordination_active", True)
                for name in member_names
            )
            slot = self._find_common_slot(member_names, blocks, hour_names, hour_index, restrictions, keep_wednesday)
            if slot is None:
                skipped.append({"subject": subject, "teachers": member_names, "reason": "no_common_slot"})
                continue

            day, start = slot
            result = self.add_manual_activity(
                subject=subject, day=day, start=start, duration=blocks, teacher=", ".join(member_names),
            )
            if not result.get("ok"):
                skipped.append({"subject": subject, "teachers": member_names, "reason": "conflict"})
                continue
            added.append({"subject": subject, "teachers": member_names, "day": day, "start": start, "duration": blocks})
            for member in member_names:
                covered[member.casefold()] = covered.get(member.casefold(), 0.0) + blocks / 2

        return added, covered, skipped

    def assign_center_and_coordination_hours(self) -> Dict[str, Any]:
        """Per a cada professor: si té el bloc fix de dimecres (Reunió
        14-15h + Coordinació 15-16h) activat, l'assigna i en resta 1h de
        les hores de centre i 1h de les de coordinació. Reparteix la resta
        de les hores de centre/coordinació enganxades a les classes que ja
        tingui, sense superar les 12h/dia si és evitable; si no hi caben
        enlloc, les assigna igualment i ho marca com a conflicte."""
        if self._academic_data_repo is None:
            return {"ok": False, "error": "academic_data_repo_unavailable", **self.state()}

        self._ensure_active_schedule_from_proposal()
        hour_names, hour_index = self._half_hour_grid()
        restrictions = {r.get("teacher"): r for r in self._academic_data_repo.list_teacher_restrictions()}
        teachers = self._academic_data_repo.list_teachers()
        active_teachers = {
            str(teacher.get("name") or "").strip().casefold()
            for teacher in teachers
            if teacher.get("name") and teacher.get("active", True)
        }
        reflowed_existing_hours = False
        for activity in list(self._engine.state.all()):
            activity_teacher_names = teacher_names(activity.teacher)
            subject = (activity.subject or "").strip().casefold()
            if (
                len(activity_teacher_names) != 1
                or activity_teacher_names[0].strip().casefold() not in active_teachers
                or subject not in {"hores de centre", "coordinació"}
            ):
                continue
            is_fixed_coordination = (
                subject == "coordinació"
                and activity.day.casefold() == self._FIXED_MEETING_DAY.casefold()
                and any(
                    fixed_subject.casefold() == subject and activity.start == fixed_start
                    for fixed_subject, fixed_start in self._FIXED_MEETING_BLOCKS
                )
            )
            if is_fixed_coordination:
                continue
            self._engine.state.remove(activity)
            reflowed_existing_hours = True

        tutored_groups: Dict[str, List[str]] = {}
        for group in self._academic_data_repo.list_groups():
            tutor = str(group.get("tutor") or "").strip()
            group_name = str(group.get("name") or "").strip()
            if tutor and group_name:
                tutored_groups.setdefault(tutor.casefold(), []).append(group_name)

        added_meetings: List[Dict[str, Any]] = []
        added_hours: List[Dict[str, Any]] = []
        daily_hours_exceeded: List[Dict[str, Any]] = []
        skipped_no_slot: List[Dict[str, Any]] = []

        # Coordinacions compartides (mateix nom a diversos professors): una
        # sola franja comuna. Les hores que cobreix es resten de cada membre.
        joint_covered = self._joint_meeting_coverage()
        shared_added, shared_covered, shared_skipped = self._place_shared_coordinations(
            hour_names, hour_index, restrictions, joint_covered
        )
        for member, hours in joint_covered.items():
            shared_covered[member] = shared_covered.get(member, 0.0) + hours
        skipped_no_slot.extend(shared_skipped)

        for teacher in teachers:
            name = teacher.get("name")
            if not name:
                continue
            # `list_teachers()` filtra pel flag intern del repositori (sempre
            # actiu en crear), no pel camp `active` de la fitxa. Un professor
            # marcat com a inactiu (o files amb noms combinats com "Eli,
            # Cristina", que no són un professor real) no ha de rebre hores
            # de centre ni el bloc fix de dimecres; si no, xocaria amb el
            # bloc del professor real al mateix dimecres 14-15h.
            if not teacher.get("active", True):
                continue

            restriction = restrictions.get(name, {})
            weekly_meeting_active = restriction.get("weekly_meeting_active", True)
            weekly_coordination_active = restriction.get("weekly_coordination_active", True)
            block_active = {"Reunió": weekly_meeting_active, "Coordinació": weekly_coordination_active}

            # Si el professor té un % de jornada, les hores de centre són les
            # del contracte (7,5 h al 100 %, vegeu `contract_hours`) i inclouen
            # la reunió i la coordinació fixes de dimecres; si no, es fa servir
            # el camp manual `center_hours` com sempre.
            contract = contract_hours(teacher.get("dedication_pct"))
            remaining_center = contract["centre"] if contract else self._to_hours(teacher.get("center_hours"))
            remaining_coordination = max(
                0.0, self._to_hours(teacher.get("coordination_hours")) - shared_covered.get(str(name).casefold(), 0.0)
            )

            existing_day_activities = [
                a for a in self._engine.state.all()
                if name in teacher_names(a.teacher) and a.day == self._FIXED_MEETING_DAY
            ]
            # Si el professor no ve aquell dia (tot el dia bloquejat), no se li
            # assigna el bloc fix: s'indica als pendents en lloc d'ignorar la seva
            # disponibilitat. La reunió només queda eximida per als qui sí que hi
            # són (la seva franja consta com a "no disponible" per no posar-hi classes).
            unavailable = self._unavailable_labels(restriction)
            meeting_day = str(self._FIXED_MEETING_DAY).casefold()
            comes_on_meeting_day = not all(
                f"{meeting_day}-{hour}" in unavailable or f"{meeting_day} {hour}" in unavailable
                for hour in hour_names
            )
            for subject, start in self._FIXED_MEETING_BLOCKS:
                if not block_active[subject]:
                    continue
                if not comes_on_meeting_day:
                    skipped_no_slot.append({"teacher": name, "subject": subject, "reason": "no_ve_aquest_dia"})
                    continue
                already_present = any(
                    (a.subject or "").strip().lower() == subject.lower() and a.start == start
                    for a in existing_day_activities
                )
                if not already_present:
                    result = self.add_manual_activity(
                        subject=subject, day=self._FIXED_MEETING_DAY, start=start, duration=2, teacher=name,
                    )
                    if result.get("ok"):
                        added_meetings.append({"teacher": name, "subject": subject})
                    else:
                        skipped_no_slot.append({"teacher": name, "subject": subject, "reason": "conflict"})
                        continue
                if subject == "Reunió":
                    remaining_center = max(0.0, remaining_center - 1.0)
                else:
                    remaining_coordination = max(0.0, remaining_coordination - 1.0)
                    if contract:
                        remaining_center = max(0.0, remaining_center - 1.0)

            # Tutoria: el tutor/a de cada grup en té 1 h lectiva setmanal (no
            # lectiva per als alumnes: no ocupa franja del grup). Només s'hi
            # assigna si no consta ja cap Tutoria d'aquest grup.
            for tutored_group in tutored_groups.get(name.casefold(), []):
                if self._group_has_tutoria(tutored_group):
                    continue
                pending, added = self._place_tutoria_for_teacher(
                    teacher=name,
                    group=tutored_group,
                    hour_names=hour_names,
                    hour_index=hour_index,
                )
                added_hours.extend(added)
                if pending > 0:
                    skipped_no_slot.append({
                        "teacher": name,
                        "subject": "Tutoria",
                        "group": tutored_group,
                        "reason": "no_student_lective_slot",
                        "pending_blocks": pending,
                    })

            for subject, remaining in (("Hores de centre", remaining_center), ("Coordinació", remaining_coordination)):
                blocks_needed = round(remaining * 2)
                if blocks_needed <= 0:
                    continue
                pending, added, exceeded = self._place_extra_hours_for_teacher(
                    teacher=name, subject=subject, blocks_needed=blocks_needed,
                    hour_names=hour_names, hour_index=hour_index,
                    allow_new_attendance_days=True,
                )
                added_hours.extend(added)
                daily_hours_exceeded.extend(exceeded)
                if pending > 0:
                    skipped_no_slot.append({"teacher": name, "subject": subject, "reason": "no_existing_day", "pending_blocks": pending})

        if reflowed_existing_hours:
            self._persist_active_schedule(clear_proposal=False)

        return {
            "ok": True,
            "added_meetings": added_meetings,
            "added_shared_coordinations": shared_added,
            "added_hours": added_hours,
            "daily_hours_exceeded": daily_hours_exceeded,
            "skipped_no_slot": skipped_no_slot,
            **self.state(),
        }


    #: Durada de la Tutoria automàtica: 1 h (2 blocs de 30 min).
    _TUTORIA_BLOCKS = 2

    def _place_tutoria_for_teacher(
        self,
        teacher: str,
        group: str,
        hour_names: List[str],
        hour_index: Dict[str, int],
    ) -> tuple:
        """Col·loca una tutoria d'una hora dins la jornada lectiva del grup."""
        target_groups = set(group_names(group))
        pfi_group = any(name.casefold() == "pfi" for name in target_groups)
        student_slots: Dict[str, set] = {}
        group_intervals: Dict[str, List[tuple]] = {}

        for activity in self._engine.state.all():
            if (
                not target_groups.intersection(group_names(activity.group))
                or is_non_class_subject(activity.subject)
                or is_tutoria_subject(activity.subject)
                or (activity.subject or "").strip().casefold() == "dinar"
                or activity.day not in self._DAY_ORDER
            ):
                continue
            start = hour_index.get(activity.start, -1)
            if start < 0:
                continue
            end = start + max(int(activity.duration or 1), 1)
            group_intervals.setdefault(activity.day, []).append((start, end))
            student_slots.setdefault(activity.day, set()).update(range(start, end))

        candidates = set()
        for day, slots in student_slots.items():
            if pfi_group:
                intervals = group_intervals[day]
                first = min(start for start, _end in intervals)
                last = max(end for _start, end in intervals)
                candidates.update((day, start) for start in range(first, last - 1))
            else:
                candidates.update(
                    (day, start)
                    for start in slots
                    if start + 1 in slots
                )

        teacher_intervals: Dict[str, List[tuple]] = {}
        for activity in self._engine.state.all():
            if not any(
                teacher.casefold() == str(name).strip().casefold()
                for name in teacher_names(activity.teacher)
            ):
                continue
            start = hour_index.get(activity.start, -1)
            if start >= 0:
                teacher_intervals.setdefault(activity.day, []).append(
                    (start, start + max(int(activity.duration or 1), 1))
                )

        def candidate_key(candidate: tuple) -> tuple:
            day, start = candidate
            day_intervals = teacher_intervals.get(day, [])
            if not day_intervals:
                return (len(hour_names), self._DAY_ORDER.index(day), start)
            distances = [
                start - end if end <= start else begin - (start + self._TUTORIA_BLOCKS)
                for begin, end in day_intervals
                if end <= start or start + self._TUTORIA_BLOCKS <= begin
            ]
            distance = min(distances, default=len(hour_names))
            return (distance, self._DAY_ORDER.index(day), start)

        for day, start in sorted(candidates, key=candidate_key):
            if any(
                interval_start < start + self._TUTORIA_BLOCKS and start < interval_end
                for interval_start, interval_end in teacher_intervals.get(day, [])
            ):
                continue
            result = self.add_manual_activity(
                subject="Tutoria",
                day=day,
                start=hour_names[start],
                duration=self._TUTORIA_BLOCKS,
                teacher=teacher,
                group=group,
            )
            if result.get("ok"):
                return 0, [{
                    "teacher": teacher,
                    "day": day,
                    "start": hour_names[start],
                    "duration": self._TUTORIA_BLOCKS,
                    "subject": "Tutoria",
                    "group": group,
                }]

        return self._TUTORIA_BLOCKS, []

    def _group_has_tutoria(self, group_name: str) -> bool:
        """True si l'horari actiu ja té una Tutoria per a aquest grup."""
        target = set(group_names(group_name))
        return any(
            is_tutoria_subject(a.subject) and target.intersection(group_names(a.group))
            for a in self._engine.state.all()
        )

    def teacher_hours_summary(self) -> List[Dict[str, Any]]:
        """Per a cada professor amb % de jornada: hores de contracte (lectives,
        centre, preparació) i hores que ja té a l'horari actiu, amb la
        diferència, perquè es vegi si falten o sobren hores lectives o de
        centre. Les lectives sumen classes, tutories i coordinacions."""
        if self._academic_data_repo is None:
            return []
        scheduled: Dict[str, Dict[str, float]] = {}
        for activity in self._engine.state.all():
            row = {
                "subject": activity.subject, "day": activity.day, "start": activity.start,
                "group": activity.group, "teacher": activity.teacher, "duration": activity.duration,
            }
            kind = classify_activity(row)
            if kind is None or kind == "dinar":
                continue  # el dinar no compta ni com a lectiva ni com a centre
            hours = (activity.duration or 0) / 2
            bucket = {"subject": "classes", "tutoria": "tutoria", "coordination": "coordination"}.get(kind, "centre")
            for name in teacher_names(activity.teacher):
                totals = scheduled.setdefault(name, {"classes": 0.0, "tutoria": 0.0, "coordination": 0.0, "centre": 0.0})
                totals[bucket] += hours
        summary = []
        for teacher in self._academic_data_repo.list_teachers():
            name = teacher.get("name")
            contract = contract_hours(teacher.get("dedication_pct"))
            if not name or not teacher.get("active", True) or contract is None:
                continue
            done = scheduled.get(name, {"classes": 0.0, "tutoria": 0.0, "coordination": 0.0, "centre": 0.0})
            lective_done = done["classes"] + done["tutoria"] + done["coordination"]
            summary.append({
                "teacher": name,
                "contract": contract,
                "scheduled": {**done, "lective": lective_done},
                "missing_lective": round(contract["lective"] - lective_done, 2),
                "missing_centre": round(contract["centre"] - done["centre"], 2),
            })
        return summary

    def _persist_active_schedule(self, clear_proposal: bool) -> None:
        previous = self._working_timetable_repo.load_snapshot()
        self._working_timetable_repo.save_snapshot(
            WorkingTimetableSnapshot(
                active_schedule=[serialize_activity(activity) for activity in self._engine.state.all()],
                current_proposal=None if clear_proposal else previous.current_proposal,
                generation_stats=None if clear_proposal else previous.generation_stats,
                unscheduled_activities=[] if clear_proposal else previous.unscheduled_activities,
                metadata={**previous.metadata, "last_source": "active_schedule"},
            )
        )
