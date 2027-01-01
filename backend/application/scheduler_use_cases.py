from __future__ import annotations

from dataclasses import replace

import re
import time as _time
import zlib
from contextlib import contextmanager
from datetime import datetime, time
from typing import Any, Dict, List, Optional, Tuple

try:
    from backend.scheduler_engine.quarter_utils import group_names, is_valid_quarter_pair, normalize_group_name, quarter_suffix, parent_and_quarter as _parent_and_quarter
    from backend.scheduler_engine.teacher_utils import teacher_label, teacher_names
    from backend.time_units import hours_to_blocks
    from backend.scheduler_engine.subject_utils import is_non_class_subject, is_non_lective_tutoria
except ModuleNotFoundError:  # pragma: no cover
    from scheduler_engine.quarter_utils import group_names, is_valid_quarter_pair, normalize_group_name, quarter_suffix, parent_and_quarter as _parent_and_quarter
    from scheduler_engine.teacher_utils import teacher_label, teacher_names
    from time_units import hours_to_blocks
    from scheduler_engine.subject_utils import is_non_class_subject, is_non_lective_tutoria

try:
    from models.teaching_block import TeachingBlock
    from models.teaching_requirement import TeachingRequirement
    from repositories.academic_data_repository import AcademicDataRepository
    from repositories.working_timetable_repository import WorkingTimetableRepository, WorkingTimetableSnapshot
    from scheduler_engine.engine import SchedulerEngine
    from scheduler_engine.generator import SchedulerGenerator
    from scheduler_engine.models import Activity, GenerationContext, Schedule, ScheduledActivity, SchoolCalendar, ScheduleProposal, TimeSlot
    from services.session_decomposer import SessionDecomposer, SessionDecompositionError
except ModuleNotFoundError:  # pragma: no cover
    from backend.models.teaching_block import TeachingBlock
    from backend.models.teaching_requirement import TeachingRequirement
    from backend.repositories.academic_data_repository import AcademicDataRepository
    from backend.repositories.working_timetable_repository import WorkingTimetableRepository, WorkingTimetableSnapshot
    from backend.scheduler_engine.engine import SchedulerEngine
    from backend.scheduler_engine.generator import SchedulerGenerator
    from backend.scheduler_engine.models import (
        Activity,
        GenerationContext,
        Schedule,
        ScheduledActivity,
        SchoolCalendar,
        ScheduleProposal,
        TimeSlot,
    )
    from backend.services.session_decomposer import SessionDecomposer, SessionDecompositionError

try:
    from backend.services.coordination_meetings import plan_meetings
    from backend.services.split_shift import split_shift_teacher_names
    from backend.services.linked_activities import blocked_message, linked_partners, move_linked, swap_into
    from backend.services.centre_hours import make_way
    from backend.services.fol_gpp import attach_fol_to_gpp, detached_fol
    from backend.services.shared_edges import mid_day_shared, move_shared_to_day_edges
    from backend.services.lunch import affected_days, ensure_lunches, lunch_warnings
except ModuleNotFoundError:  # pragma: no cover
    from services.coordination_meetings import plan_meetings
    from services.split_shift import split_shift_teacher_names
    from services.linked_activities import blocked_message, linked_partners, move_linked, swap_into
    from services.centre_hours import make_way
    from services.fol_gpp import attach_fol_to_gpp, detached_fol
    from services.shared_edges import mid_day_shared, move_shared_to_day_edges
    from services.lunch import affected_days, ensure_lunches, lunch_warnings

from .serializers import serialize_activity, serialize_conflict, serialize_conflicts, serialize_proposal


# El màxim de dies d'assistència és cedible com a últim recurs: s'accepta i es mostra a `unmet`.
RELAXED_CONFLICT_TYPES = {"group_same_subject_day", "teacher_max_days", "teacher_max_attendance_days", "teacher_max_span"}
_FIXED_COORDINATION_MEETINGS = {"gràfic", "pfi", "com"}
# Límits que poden tenir excepcions aprovades en una proposta.
EXCEPTION_CONFLICT_TYPES = {
    "teacher_max_days", "teacher_max_attendance_days", "teacher_max_span", "group_min_daily_hours",
}


class SchedulerUseCases:
    # Temps màxim (s) de la cerca de recol·locació quan es mou una classe amb
    # arrossegar: passat aquest temps es dóna el moviment per no vàlid.
    _REFLOW_SEARCH_TIME_S = 3.0


    @staticmethod
    def _conflict_key(conflict: Any) -> tuple:
        if conflict.type in EXCEPTION_CONFLICT_TYPES:
            # Es compara per qui i quin dia, no per hora ni per activitats.
            return (conflict.type, conflict.day, conflict.teacher, (conflict.data or {}).get("group"))
        return (
            conflict.type,
            conflict.day,
            conflict.start,
            conflict.teacher,
            conflict.room,
            frozenset(conflict.activities or []),
        )

    def _restricted_slots_for(self, teacher: str, group: str) -> set:
        """Franges (dia, hora) marcades com a no disponibles per aquest
        professor o grup a les seves restriccions (independent dels
        conflictes d'activitat contra activitat que ja comprova validate())."""
        restricted: set = set()
        for record in self._academic_data_repo.active_teacher_restrictions():
            if teacher and record.get("teacher") == teacher:
                for slot in record.get("unavailable_slots", []):
                    parts = str(slot).split(" ", 1)
                    if len(parts) == 2:
                        restricted.add((parts[0], parts[1]))
        for record in self._academic_data_repo.active_group_restrictions():
            if group and record.get("group") == group:
                for slot in record.get("unavailable_slots", []):
                    parts = str(slot).split(" ", 1)
                    if len(parts) == 2:
                        restricted.add((parts[0], parts[1]))
        return restricted

    def _suggest_alternative_slots(
        self,
        base_activities: List["Activity"],
        target_activity: "Activity",
        exclude_pairs: set,
        baseline_keys: set,
        max_results: int = 3,
    ) -> List[Dict[str, str]]:
        """Try every (day, start) combo and return up to max_results where
        target_activity would fit without introducing new conflicts, and
        that aren't marked as unavailable for this teacher/group."""
        day_names = self._time_labels.get("day_names", [])
        hour_names = self._time_labels.get("hour_names", [])
        restricted_slots = self._restricted_slots_for(target_activity.teacher, target_activity.group)
        length = max(int(target_activity.duration or 1), 1)
        group_set = set(group_names(target_activity.group))
        candidates: List[tuple] = []

        for day_position, day in enumerate(day_names):
            for position, start in enumerate(hour_names[:-1]):  # l'última etiqueta no és una franja
                if (day, start) in exclude_pairs or (day, start) in restricted_slots:
                    continue
                if position + length > len(hour_names) - 1:
                    continue  # no hi cap abans del final de la jornada

                candidate = Activity(
                    id=target_activity.id,
                    teacher=target_activity.teacher,
                    subject=target_activity.subject,
                    group=target_activity.group,
                    room=target_activity.room,
                    day=day,
                    start=start,
                    duration=target_activity.duration,
                    fixed=bool(getattr(target_activity, "fixed", False)),
                )
                schedule = self._build_schedule(base_activities + [candidate])
                conflicts = self._scheduler_engine.validate(schedule)
                if any(self._conflict_key(c) not in baseline_keys for c in conflicts):
                    continue
                # Es prefereixen les franges que no deixen forats al grup (i, a igualtat, les
                # d'un dia menys carregat), en lloc de les primeres de la setmana.
                with_candidate = base_activities + [candidate]
                gaps = self._group_gap_slots(with_candidate, group_set, {day}) if group_set else 0
                day_load = sum(
                    item.duration for item in base_activities
                    if item.day == day and group_set & set(group_names(item.group))
                )
                candidates.append((gaps, day_load, day_position, position, {"day": day, "start": start}))

        candidates.sort(key=lambda item: item[:4])
        return [item[4] for item in candidates[:max_results]]

    def __init__(
        self,
        requirement_repo: Any,
        scheduler_engine: SchedulerEngine,
        proposal_store: Dict[str, ScheduleProposal],
        school_calendar: SchoolCalendar | None = None,
        time_labels: Dict[str, List[str]] | None = None,
        academic_data_repo: AcademicDataRepository | None = None,
        working_timetable_repo: WorkingTimetableRepository | None = None,
    ) -> None:
        self._requirement_repo = requirement_repo
        self._scheduler_engine = scheduler_engine
        self._proposal_store = proposal_store
        self._school_calendar = school_calendar or SchoolCalendar()
        self._time_labels = time_labels or {"day_names": [], "hour_names": []}
        self._academic_data_repo = academic_data_repo
        self._working_timetable_repo = working_timetable_repo
        self._move_history: Dict[str, List[Any]] = {}
        self._redo_history: Dict[str, List[Any]] = {}
        if academic_data_repo is not None:
            self._scheduler_engine.configuration_provider = self._build_configuration

    def clear_proposals(self) -> None:
        self._proposal_store.clear()
        self._move_history.clear()
        self._redo_history.clear()

    def _generate_empty_generation_result(self) -> Dict[str, Any]:
        """Return an explicit empty state until an academic workbook is imported."""
        return {
            "valid": False,
            "best_proposal": None,
            "proposals": [],
            "scores": [],
            "conflicts": [],
            "statistics": {
                "source": "academic_workbook",
                "fixed_activities_total": 0,
                "floating_activities_total": 0,
                "unscheduled_activities_total": 0,
                "proposals_generated": 0,
            },
            "unscheduled_activities": [],
        }

    def validate(self, activities: List[Dict[str, Any]]) -> List[Any]:
        schedule = Schedule()
        for activity in activities:
            schedule.add(
                Activity(
                    id=activity["id"],
                    teacher=activity["teacher"],
                    subject=activity["subject"],
                    group=activity["group"],
                    room=activity["room"],
                    day=activity["day"],
                    start=activity["start"],
                    duration=activity["duration"],
                )
            )

        engine = SchedulerEngine()
        return engine.validate(schedule)

    def generate_proposals(self, requirement_ids: List[str]) -> Dict[str, Any]:
        with self._frozen_configuration():
            return self._generate_proposals(requirement_ids)

    def _generate_proposals(self, requirement_ids: List[str]) -> Dict[str, Any]:
        if not requirement_ids:
            if self._academic_data_repo is not None and self._academic_data_repo.active_teaching_assignments():
                return self.generate_proposals_from_academic_data()
            return self._generate_empty_generation_result()

        requirements: List[TeachingRequirement] = []
        for requirement_id in requirement_ids:
            requirement = self._requirement_repo.get(requirement_id)
            if requirement is not None:
                requirements.append(requirement)

        if not requirements:
            raise LookupError("requirements_not_found")

        context = GenerationContext(
            school_calendar=self._school_calendar,
            existing_scheduled_activities=(),
            fixed_activities=(),
            blocked_time_slots=(),
            configuration={"room_constraints_enabled": False},
        )
        generator = SchedulerGenerator()
        generation_result = generator.generate(requirements, context)

        if not generation_result.valid or not generation_result.proposals:
            raise RuntimeError("generation_failed")

        for proposal in generation_result.proposals:
            self._proposal_store[proposal.id] = proposal

        if generation_result.schedule_proposal is not None:
            self._proposal_store[generation_result.schedule_proposal.id] = generation_result.schedule_proposal
            self._persist_proposal_state(generation_result.schedule_proposal, generation_result.statistics, [])

        return {
            "valid": generation_result.valid,
            "best_proposal": serialize_proposal(generation_result.schedule_proposal),
            "proposals": [serialize_proposal(proposal) for proposal in generation_result.proposals],
            "scores": [proposal.score for proposal in generation_result.proposals],
            "conflicts": [
                [serialize_conflict(conflict) for conflict in proposal.conflicts]
                for proposal in generation_result.proposals
            ],
            "statistics": generation_result.statistics,
            "unscheduled_activities": [],
        }

    def generate_proposals_from_academic_data(self) -> Dict[str, Any]:
        if self._academic_data_repo is None:
            return self._generate_empty_generation_result()

        assignments = self._academic_data_repo.active_canonical_assignments()
        if not assignments:
            return self._generate_empty_generation_result()

        day_names = self._time_labels.get("day_names", [])
        hour_names = self._time_labels.get("hour_names", [])
        day_indexes = {normalize_group_name(name): index for index, name in enumerate(day_names)}
        hour_indexes = {
            minutes: index
            for index, name in enumerate(hour_names)
            if (minutes := self._parse_time_to_minutes(name, hour_names)) is not None
        }

        group_restrictions = self._academic_data_repo.active_group_restrictions()
        locked_group_names = {
            normalize_group_name(restriction.get("group"))
            for restriction in group_restrictions
            if restriction.get("locked")
        }
        locked_placements = (
            self._build_locked_placements(locked_group_names) if locked_group_names else {}
        )

        flexible_assignments = []
        fixed_scheduled_activities: List[ScheduledActivity] = []
        for assignment in assignments:
            assignment = self._apply_locked_placement(assignment, locked_group_names, locked_placements)
            fixed_day = normalize_group_name(assignment.get("fixed_day"))
            fixed_start = self._parse_time_to_minutes(assignment.get("fixed_start"), hour_names)
            fixed_day_index = day_indexes.get(fixed_day)
            fixed_start_index = hour_indexes.get(fixed_start)
            if fixed_day_index is not None and fixed_start_index is not None:
                fixed_scheduled_activities.append(
                    self._build_fixed_activity_from_assignment(
                        assignment, fixed_day_index, fixed_start_index
                    )
                )
            else:
                flexible_assignments.append(assignment)

        teacher_restrictions = self._academic_data_repo.active_teacher_restrictions()

        restricted_teacher_names = {
            name
            for restriction in teacher_restrictions
            if restriction.get("unavailable_slots") or restriction.get("preferred_availability")
            for name in teacher_names(restriction.get("teacher"))
        }
        restricted_group_names = {
            (restriction.get("group") or "").strip()
            for restriction in group_restrictions
            if (
                restriction.get("unavailable_slots")
                or restriction.get("preferred_availability")
                or restriction.get("daily_start_time")
                or restriction.get("daily_max_end_time")
                or restriction.get("daily_windows")
                or restriction.get("max_days")
            )
        }
        max_days_teacher_names = set(self._build_teacher_max_days_constraints(teacher_restrictions))
        requirements = [
            self._build_requirement_from_assignment(
                index,
                assignment,
                restricted_teacher_names,
                restricted_group_names,
                max_days_teacher_names,
            )
            for index, assignment in enumerate(flexible_assignments, start=1)
        ]
        self._apply_ed_absence_teaching_preferences(
            requirements, teacher_restrictions, day_names, hour_names
        )
        blocked_activities = self._build_blocked_activities_from_restrictions(
            teacher_restrictions,
            group_restrictions,
        )
        requirements = self._order_requirements_by_scarce_days(
            requirements, blocked_activities, max_days_teacher_names
        )
        # Reunions de coordinació conjuntes: s'hi reserva l'hora abans de generar
        # les classes (com una activitat fixa), perquè no hi quedin tapades.
        meeting_activities, meeting_report = self._plan_coordination_meeting_activities(
            blocked_activities, day_names, hour_names
        )
        fixed_scheduled_activities += meeting_activities
        blocked_activities += fixed_scheduled_activities

        split_groups = {
            (group.get("name") or "").strip()
            for group in self._academic_data_repo.list_groups()
            if group.get("is_split")
        }

        context = GenerationContext(
            school_calendar=self._school_calendar,
            existing_scheduled_activities=tuple(blocked_activities),
            fixed_activities=tuple(fixed_scheduled_activities),
            blocked_time_slots=(),
            configuration={
                "room_constraints_enabled": True,
                "day_names": day_names,
                "hour_names": hour_names,
                "split_groups": split_groups,
                "group_time_window_constraints": self._build_group_time_window_constraints(group_restrictions, hour_names),
                "group_max_days_constraints": self._build_group_max_days_constraints(group_restrictions),
                "group_min_daily_hours_constraints": self._build_group_min_daily_hours_constraints(group_restrictions),
                "teacher_max_days_constraints": self._build_teacher_max_days_constraints(teacher_restrictions),
                "teacher_max_span_constraints": self._build_teacher_max_span_constraints(teacher_restrictions),
                "teacher_split_shift": sorted(split_shift_teacher_names(self._academic_data_repo.list_teachers())),
                "teacher_max_span_strict": self._TEACHER_MAX_SPAN_STRICT,
                "teacher_hard_span_slots": int(self._TEACHER_HARD_SPAN_HOURS * 2),
                "teacher_max_long_days": self._TEACHER_MAX_LONG_DAYS,
                "teacher_max_attendance_days_constraints": self._build_teacher_max_days_constraints(
                    teacher_restrictions, key="max_attendance_days"
                ),
                # Assignatures que han d'anar una darrere l'altra (columna
                # "Consecutiva amb"): el generador les reordena amb les
                # mateixes restriccions de la col·locació normal.
                "consecutive_pairs": [
                    {
                        "a": (
                            str(first.get("subject") or "").strip(),
                            str(first.get("group") or "").strip(),
                            str(first.get("teacher") or "").strip(),
                        ),
                        "b": (
                            str(second.get("subject") or "").strip(),
                            str(second.get("group") or "").strip(),
                            str(second.get("teacher") or "").strip(),
                        ),
                    }
                    for first, second in self._resolve_consecutive_pairs(assignments)
                ],
                # Assignacions amb \"Durades de sessió permeses\" de 2+ sessions
                # (p.ex. 2+1): poden caure el mateix dia.
                "same_day_split": self._same_day_split_configuration(assignments),
            },
        )

        generator = SchedulerGenerator()
        generation_result = generator.generate(requirements, context)
        if not generation_result.valid or not generation_result.proposals:
            raise RuntimeError("generation_failed")

        fixed_activities = [
            self._scheduled_to_activity(activity, day_names, hour_names) for activity in fixed_scheduled_activities
        ]
        payload_for_merge = {"fixed_activities": fixed_scheduled_activities, "floating_blocks": []}
        proposals = [
            self._merge_fixed_activities_into_proposal(
                proposal,
                payload_for_merge,
                fixed_activities,
                day_names,
                hour_names,
            )
            for proposal in generation_result.proposals
        ]
        proposals = [
            self._apply_consecutive_group_preferences(proposal, assignments, hour_names)
            for proposal in proposals
        ]
        for proposal in proposals:
            original_positions = {
                id(activity): (activity.day, activity.start)
                for activity in proposal.activities
            }
            baseline_schedule = self._build_schedule(list(proposal.activities))
            baseline_conflicts = self._scheduler_engine.validate(baseline_schedule)
            baseline_keys = {self._conflict_key(conflict) for conflict in baseline_conflicts}
            compacted_activities = self._compact_without_conflicts(list(proposal.activities), baseline_keys)
            default_breaks: List[tuple] = []
            proposal.activities = self._insert_default_group_breaks(compacted_activities, default_breaks)
            positions_before_alignment = {
                id(activity): (activity.day, activity.start) for activity in proposal.activities
            }
            gaps_before_alignment = self._group_gap_violations(proposal.activities)
            aligned_proposal = self._apply_quarter_pair_alignment(proposal)
            if self._group_gap_violations(aligned_proposal.activities) > gaps_before_alignment:
                # Alinear les 1Q/2Q no pot deixar un forat de 2 o més franges a cap grup.
                for activity in aligned_proposal.activities:
                    previous = positions_before_alignment.get(id(activity))
                    if previous is not None:
                        activity.day, activity.start = previous
            final_schedule = self._build_schedule(list(aligned_proposal.activities))
            final_conflicts = self._scheduler_engine.validate(final_schedule)
            new_conflicts = [
                conflict
                for conflict in final_conflicts
                if self._conflict_key(conflict) not in baseline_keys
            ]
            if new_conflicts:
                for activity in proposal.activities:
                    original_position = original_positions.get(id(activity))
                    if original_position is not None:
                        activity.day, activity.start = original_position
                proposal.conflicts = baseline_conflicts
            else:
                proposal.activities = aligned_proposal.activities
                proposal.conflicts = final_conflicts
            # Ajustos finals, independents de si la compactació s'ha conservat o
            # descartat: cada pas es valida pel seu compte i només es queda el que
            # no crea cap conflicte nou.
            self._center_unequal_quarter_pairs(proposal.activities)
            self._spread_group_days(proposal.activities, assignments)
            # Els ajustos anteriors poden desfer o fer inútil el pati: es torna a
            # comprovar al final (només actua en dies amb més de 4 h seguides).
            # Aquest darrer pati es valida també en conjunt: si crea cap conflicte
            # nou, es desfà (posicions i patis anotats).
            keys_before = {self._conflict_key(c) for c in self._scheduler_engine.validate(self._build_schedule(list(proposal.activities)))}
            positions_before_final = {id(a): (a.day, a.start) for a in proposal.activities}
            breaks_before_final = list(default_breaks)
            self._insert_default_group_breaks(proposal.activities, default_breaks)
            keys_after = {self._conflict_key(c) for c in self._scheduler_engine.validate(self._build_schedule(list(proposal.activities)))}
            if keys_after - keys_before:
                for a in proposal.activities:
                    a.day, a.start = positions_before_final[id(a)]
                default_breaks[:] = breaks_before_final
            proposal.metadata = {
                **(proposal.metadata or {}),
                "default_breaks": [list(item) for item in default_breaks],
            }
            # `_apply_quarter_pair_alignment` retorna una còpia de la proposta: el
            # resultat s'ha de desar a la proposta original (la que es retorna),
            # no a la còpia, o es perdrien el repàs d'extrems i els conflictes.
            aligned_proposal = self._apply_quarter_pair_alignment(proposal)
            proposal.activities = self._repair_shared_gi_gp_day_edges(
                aligned_proposal.activities, generator, context
            )
            proposal.conflicts = self._scheduler_engine.validate(self._build_schedule(list(proposal.activities)))
        preferred_by_assignment: Dict[tuple, set] = {}
        for assignment in assignments:
            wanted = self._preferred_days_for(assignment)
            if wanted:
                key = (
                    str(assignment.get("subject") or "").strip().casefold(),
                    str(assignment.get("group") or "").strip().casefold(),
                    str(assignment.get("teacher") or "").strip().casefold(),
                )
                preferred_by_assignment[key] = {
                    item.strip().casefold() for item in re.split(r"[,;/+]", wanted) if item.strip()
                }

        def preferred_day_misses(proposal: ScheduleProposal) -> int:
            """Classes que cauen fora del seu dia preferit (no compta si no en tenen)."""
            return sum(
                1
                for item in proposal.activities
                if preferred_by_assignment.get(
                    (str(item.subject).strip().casefold(), str(item.group).strip().casefold(), str(item.teacher).strip().casefold())
                )
                and str(item.day).strip().casefold()
                not in preferred_by_assignment[
                    (str(item.subject).strip().casefold(), str(item.group).strip().casefold(), str(item.teacher).strip().casefold())
                ]
            )

        consecutive_pairs = self._resolve_consecutive_pairs(assignments)

        def unjoined_pairs(proposal: ScheduleProposal) -> List[str]:
            """Parelles "Consecutiva amb" les dues sessions de les quals no queden una darrere l'altra."""
            hour_index = {name: position for position, name in enumerate(self._time_labels.get("hour_names", []))}

            def sessions(assignment: Dict[str, Any]) -> List[Activity]:
                wanted = (
                    str(assignment.get("subject") or "").strip().casefold(),
                    str(assignment.get("group") or "").strip().casefold(),
                    str(assignment.get("teacher") or "").strip().casefold(),
                )
                return [
                    item for item in proposal.activities
                    if (str(item.subject).strip().casefold(), str(item.group).strip().casefold(), str(item.teacher).strip().casefold()) == wanted
                ]

            unjoined: List[str] = []
            for first, second in consecutive_pairs:
                first_sessions, second_sessions = sessions(first), sessions(second)
                if not first_sessions or not second_sessions:
                    continue  # una de les dues no s'ha col·locat: ja surt com a avís
                joined = any(
                    a.day == b.day
                    and a.start in hour_index and b.start in hour_index
                    and (hour_index[a.start] + a.duration == hour_index[b.start]
                         or hour_index[b.start] + b.duration == hour_index[a.start])
                    for a in first_sessions for b in second_sessions
                )
                if not joined:
                    unjoined.append(f"{first.get('subject')} · {first.get('group')} ({first.get('teacher')} / {second.get('teacher')})")
            return unjoined

        for proposal in proposals:
            pending_pairs = unjoined_pairs(proposal)
            proposal.metadata = {
                **(proposal.metadata or {}),
                "preferred_day_misses": preferred_day_misses(proposal),
                "unjoined_consecutive": pending_pairs,
            }
        proposals.sort(
            key=lambda proposal: (
                len(proposal.warnings),
                # A igualtat de col·locació, la proposta amb menys conflictes dures
                # (les regles relaxades no compten: es mostren com a incompliments).
                len([c for c in (proposal.conflicts or []) if c.type not in RELAXED_CONFLICT_TYPES]),
                len((proposal.metadata or {}).get("unjoined_consecutive") or []),
                (proposal.metadata or {}).get("preferred_day_misses", 0),
                -proposal.score,
            )
        )

        for proposal in proposals:
            self._proposal_store[proposal.id] = proposal

        best_proposal = proposals[0]

        # Forats dels professors: només es treballen a la proposta guanyadora (fer-ho
        # a totes les propostes multiplicaria el temps de generació).
        self._reduce_teacher_gaps(best_proposal.activities, assignments)
        # Segona passada de forats: intercanvis entre classes d'un mateix grup.
        try:
            from backend.services.gap_swaps import reduce_gaps_by_swapping, _key
        except ModuleNotFoundError:  # pragma: no cover
            from services.gap_swaps import reduce_gaps_by_swapping, _key
        keep = set(preferred_by_assignment) | {
            tuple(str(item.get(field) or "").strip().casefold() for field in ("subject", "group", "teacher"))
            for pair in consecutive_pairs for item in pair
        }
        reduce_gaps_by_swapping(
            best_proposal.activities,
            self._time_labels.get("hour_names", []),
            lambda items: {
                self._conflict_key(c) for c in self._scheduler_engine.validate(self._build_schedule(list(items)))
            },
            lambda item: (
                not item.fixed
                and _key(item) not in keep
                and len(group_names(item.group)) == 1
                and str(item.subject or "").strip().casefold() not in self._NON_SPREADABLE_SUBJECTS
                and not is_non_class_subject(item.subject)
                and quarter_suffix(item.subject) is None
                and quarter_suffix(item.group) is None
            ),
        )
        # FOL enganxat al GPP: l'última passada, perquè cap ajust el torni a separar.
        fol_hour_names = self._time_labels.get("hour_names", [])
        attach_fol_to_gpp(
            best_proposal.activities,
            fol_hour_names,
            lambda items: {
                self._conflict_key(c) for c in self._scheduler_engine.validate(self._build_schedule(list(items)))
            },
            self._group_gap_violations,
        )
        # Compartides GI+GP que han quedat enmig del dia: a principi o a final.
        move_shared_to_day_edges(
            best_proposal.activities,
            fol_hour_names,
            lambda items: {
                self._conflict_key(c) for c in self._scheduler_engine.validate(self._build_schedule(list(items)))
            },
            self._group_gap_violations,
        )
        fol_warnings = [
            f"No es compleix: {item.subject} ({item.teacher}, {item.group}) no queda enganxat a cap GPP."
            for item in detached_fol(best_proposal.activities, fol_hour_names)
        ] + [
            f"No es compleix: {item.subject} ({item.teacher}, {item.group}) queda enmig del dia."
            for item in mid_day_shared(best_proposal.activities, fol_hour_names)
        ]
        # Dinar, hores de centre i coordinació: ja a la proposta, no en acceptar.
        if self._academic_data_repo is not None:
            try:
                from backend.services.proposal_hours import with_extra_hours
            except ModuleNotFoundError:  # pragma: no cover
                from services.proposal_hours import with_extra_hours
            for proposal in proposals:
                proposal.activities = with_extra_hours(
                    proposal.activities,
                    self._academic_data_repo,
                    self._scheduler_engine.configuration_provider,
                )
        best_proposal.conflicts = self._scheduler_engine.validate(
            self._build_schedule(list(best_proposal.activities))
        )

        # Les reunions de coordinació que no s'han pogut planificar surten al
        # panell d'incidències de generació (s'afegeix després d'ordenar, perquè
        # afecta per igual totes les propostes i no ha de canviar quina és la millor).
        coordination_warnings = self._coordination_unplanned_warnings(meeting_report)
        for proposal in proposals:
            proposal.warnings = [
                *(proposal.warnings or []),
                *coordination_warnings,
                *self._missing_break_warnings(proposal.activities),
                *lunch_warnings(proposal.activities, fol_hour_names),
            ]
        best_proposal.warnings = [*best_proposal.warnings, *fol_warnings]

        # Unifica "Incidències de generació" i "Sense franja": totes dues
        # han de mostrar exactament les mateixes activitats no col·locades.
        # Abans es calculaven per vies separades (aquí sempre quedava buit).
        unscheduled_from_warnings = [
            {
                "id": warning.get("id"),
                "teacher": warning.get("teacher", ""),
                "subject": warning.get("subject", ""),
                "group": warning.get("group", ""),
                "room": "",
                "duration": warning.get("duration", 1),
                "reason": warning.get("reason", ""),
            }
            for warning in (best_proposal.warnings or [])
            if isinstance(warning, dict) and warning.get("id") is not None
        ]
        for proposal in proposals:
            proposal.metadata = {**(proposal.metadata or {}), "unscheduled_activities": unscheduled_from_warnings}

        self._persist_proposal_state(
            best_proposal,
            {
                **generation_result.statistics,
                "source": "academic_workbook",
                "fixed_activities_total": len(fixed_activities),
            },
            unscheduled_from_warnings,
        )

        return {
            "valid": generation_result.valid,
            "best_proposal": serialize_proposal(best_proposal),
            "proposals": [serialize_proposal(proposal) for proposal in proposals],
            "scores": [proposal.score for proposal in proposals],
            "conflicts": [
                [serialize_conflict(conflict) for conflict in proposal.conflicts]
                for proposal in proposals
            ],
            "statistics": {
                **generation_result.statistics,
                "source": "academic_workbook",
                "fixed_activities_total": len(fixed_activities),
            },
            "unscheduled_activities": unscheduled_from_warnings,
            "coordination_meetings": meeting_report,
        }

    def _clear_stale_group_break_restrictions(self, activities: List[Activity]) -> None:
        """Remove saved group breaks that are now covered by a class.

        This also handles combined groups: a GP break is stale if a GI, GP
        activity occupies the same slot.
        """
        academic_repo = getattr(self, "_academic_data_repo", None)
        if academic_repo is None:
            return

        hour_names = getattr(self, "_time_labels", {}).get("hour_names", [])
        day_names = getattr(self, "_time_labels", {}).get("day_names", [])
        hour_minutes = {
            str(name).strip().casefold(): minutes
            for name in hour_names
            if (minutes := self._parse_time_to_minutes(str(name), hour_names)) is not None
        }
        day_keys = {str(name).strip().casefold() for name in day_names}

        for restriction in academic_repo.list_group_restrictions():
            break_slots = list(restriction.get("break_slots") or [])
            if not break_slots:
                continue

            restriction_groups = set(group_names(restriction.get("group") or ""))
            if not restriction_groups:
                restriction_groups = {(restriction.get("group") or "").strip().casefold()}

            kept_slots: List[str] = []
            stale_days: List[str] = []
            for slot in break_slots:
                slot_text = str(slot).strip()
                day_label, _, start_label = slot_text.rpartition(" ")
                day_key = day_label.strip().casefold()
                break_start = hour_minutes.get(start_label.strip().casefold())
                if day_key not in day_keys or break_start is None:
                    kept_slots.append(slot_text)
                    continue

                overlap = False
                for activity in activities:
                    if is_non_class_subject(activity.subject):
                        continue
                    if str(activity.day).strip().casefold() != day_key:
                        continue
                    activity_groups = set(group_names(activity.group))
                    if not (restriction_groups & activity_groups):
                        continue
                    activity_start = hour_minutes.get(str(activity.start).strip().casefold())
                    if activity_start is None:
                        continue
                    activity_end = activity_start + max(int(activity.duration or 1), 1) * 30
                    if activity_start < break_start + 30 and break_start < activity_end:
                        overlap = True
                        break

                if overlap:
                    stale_days.append(day_label)
                else:
                    kept_slots.append(slot_text)

            if len(kept_slots) == len(break_slots):
                continue

            updated = dict(restriction)
            updated["break_slots"] = kept_slots
            updated["break_days"] = [
                day for day in (restriction.get("break_days") or [])
                if not any(str(day).strip().casefold() == stale.casefold() for stale in stale_days)
            ]
            academic_repo.upsert_group_restriction(updated)

    def accept_proposal(self, proposal_id: str) -> Dict[str, Any]:
        proposal = self._proposal_store.get(proposal_id)
        if proposal is None:
            raise LookupError("proposal_not_found")

        unscheduled = (proposal.metadata or {}).get("unscheduled_activities", [])
        if unscheduled:
            return {
                "ok": False,
                "error": "unscheduled_activities_pending",
                "unscheduled_activities": unscheduled,
            }

        # Amb la configuració completa: si no, la validació d'acceptar ignorava les
        # franges no disponibles, les finestres horàries i els màxims de dies.
        shown = self._working_timetable_repo.load_snapshot().current_proposal
        activities = list(proposal.activities)
        if shown and shown.get("id") == proposal_id:
            activities = [Activity(**item) for item in shown["activities"]]
        self._clear_stale_group_break_restrictions(activities)
        accepted_schedule = self._build_schedule(activities)

        conflicts = self._scheduler_engine.validate(accepted_schedule)
        # Regles relaxades (assignatura repetida el mateix dia, màxim de dies de
        # professor): el solver les pot incomplir per col·locar-ho tot i la
        # proposta s'accepta, però es retornen a `unmet` perquè es vegin.
        unmet = [c for c in conflicts if c.type in RELAXED_CONFLICT_TYPES]
        blocking = [c for c in conflicts if c.type not in RELAXED_CONFLICT_TYPES]
        if blocking:
            return {
                "ok": False,
                "conflicts": serialize_conflicts(blocking),
            }

        self._scheduler_engine.load(accepted_schedule)
        self._persist_active_schedule(clear_proposal=True)
        return {
            "ok": True,
            "message": "Proposal accepted",
            "unmet": serialize_conflicts(unmet),
        }

    def move_proposal_activity(
        self,
        proposal_id: str,
        activity_id: int,
        day: str,
        start: str,
    ) -> Dict[str, Any]:

        proposal = self._proposal_store.get(proposal_id)

        if proposal is None:
            raise LookupError("proposal_not_found")

        # La proposta a la vista pot haver canviat (p. ex. amb el botó Descans).
        if self._working_timetable_repo is not None:
            shown = self._working_timetable_repo.load_snapshot().current_proposal
            if shown and shown.get("id") == proposal_id:
                proposal = replace(proposal, activities=[Activity(**item) for item in shown["activities"]])

        current_activities = [
            Activity(
                id=activity.id,
                teacher=activity.teacher,
                subject=activity.subject,
                group=activity.group,
                room=activity.room,
                day=activity.day,
                start=activity.start,
                duration=activity.duration,
                fixed=bool(getattr(activity, "fixed", False)),
            )
            for activity in proposal.activities
        ]

        baseline_schedule = self._build_schedule(current_activities)
        baseline_conflicts = self._scheduler_engine.validate(baseline_schedule)
        baseline_keys = {self._conflict_key(conflict) for conflict in baseline_conflicts}

        target_activity = next(
            (item for item in current_activities if item.id == activity_id),
            None,
        )

        unscheduled_activities = list((proposal.metadata or {}).get("unscheduled_activities", []))
        newly_placed = False
        previous_day = previous_start = None
        linked_previous: Dict[int, Tuple[str, str]] = {}

        if target_activity is None:
            # Not yet on the schedule: it may be one of the "unscheduled"
            # activities shown as incidences, which the user is placing
            # manually via drag & drop.
            pending_activity = next(
                (item for item in unscheduled_activities if item.get("id") == activity_id),
                None,
            )
            if pending_activity is None:
                return {
                    "ok": False,
                    "error": "activity_not_found",
                    "proposal": serialize_proposal(proposal),
                }

            target_activity = Activity(
                id=pending_activity["id"],
                teacher=pending_activity.get("teacher", ""),
                subject=pending_activity.get("subject", ""),
                group=pending_activity.get("group", ""),
                room=pending_activity.get("room", ""),
                day=day,
                start=start,
                duration=pending_activity.get("duration", 1),
            )
            current_activities.append(target_activity)
            newly_placed = True
        else:
            previous_day = target_activity.day
            previous_start = target_activity.start
            hour_names = self._time_labels.get("hour_names", [])
            partners = linked_partners(
                current_activities,
                target_activity,
                hour_names,
                self._resolve_consecutive_pairs(self._academic_data_repo.active_canonical_assignments()),
            )
            target_activity.day = day
            target_activity.start = start
            linked_previous = move_linked(partners, day, start, hour_names)

        def new_conflict_ids():
            return {
                i for c in self._scheduler_engine.validate(self._build_schedule(current_activities))
                if self._conflict_key(c) not in baseline_keys for i in (c.activities or [])
            }

        with self._frozen_configuration():
            centre_previous = make_way(
                current_activities, {target_activity.id, *linked_previous},
                self._time_labels.get("day_names", []), self._time_labels.get("hour_names", []),
                new_conflict_ids,
            )

        candidate_schedule = self._build_schedule(current_activities)
        conflicts = self._scheduler_engine.validate(candidate_schedule)

        new_conflicts = [
            conflict
            for conflict in conflicts
            if self._conflict_key(conflict) not in baseline_keys
        ]

        blocking: List[Activity] = []
        swapped: List[int] = []
        if new_conflicts:
            conflict_ids = {i for c in new_conflicts for i in (c.activities or [])}
            blocking = [
                a for a in current_activities
                if a.id in conflict_ids and a is not target_activity and a.id not in linked_previous
            ]
            if self._reflow_activity_list(
                current_activities, target_activity, day, start, baseline_keys, locked_ids=set(linked_previous)
            ):
                conflicts = self._scheduler_engine.validate(self._build_schedule(current_activities))
                new_conflicts = [
                    conflict
                    for conflict in conflicts
                    if self._conflict_key(conflict) not in baseline_keys
                ]

        def keys(items):
            return {self._conflict_key(c) for c in self._scheduler_engine.validate(self._build_schedule(list(items)))}

        if (
            new_conflicts and not newly_placed
            and not any(getattr(b, "fixed", False) for b in blocking)
            and swap_into(
                current_activities, target_activity, previous_day, previous_start, blocking,
                self._time_labels.get("hour_names", []), keys, baseline_keys,
            )
        ):
            conflicts = self._scheduler_engine.validate(self._build_schedule(current_activities))
            new_conflicts = []
            swapped = [b.id for b in blocking]

        if new_conflicts:
            for item in current_activities:
                if item.id in centre_previous:
                    item.day, item.start = centre_previous[item.id]
            exclude_pairs = {(day, start)}
            if not newly_placed:
                exclude_pairs.add((previous_day, previous_start))
                base_activities = [a for a in current_activities if a is not target_activity]
                target_activity.day = previous_day
                target_activity.start = previous_start
                for item in current_activities:
                    if item.id in linked_previous:
                        item.day, item.start = linked_previous[item.id]
            else:
                current_activities.remove(target_activity)
                base_activities = current_activities

            suggestions = self._suggest_alternative_slots(
                base_activities, target_activity, exclude_pairs, baseline_keys
            )

            return {
                "ok": False,
                "error": "validation_failed",
                "conflicts": [{"message": blocked_message(blocking)}, *serialize_conflicts(new_conflicts)],
                "suggested_slots": suggestions,
                "proposal": serialize_proposal(proposal),
            }

        # Dinar: es torna a revisar sense tocar el que s'acaba de moure.
        hour_names = self._time_labels.get("hour_names", [])
        warnings = proposal.warnings
        if "12:00" in hour_names and "16:00" in hour_names:
            moved = {activity_id, *linked_previous, *swapped}
            locked = [a for a in current_activities if a.id in moved and not a.fixed]
            for item in locked:
                item.fixed = True
            ensure_lunches(
                current_activities, hour_names, keys,
                self._resolve_consecutive_pairs(self._academic_data_repo.active_canonical_assignments())
                if self._academic_data_repo is not None else (),
                affected_days(current_activities, moved),
            )
            for item in locked:
                item.fixed = False
            warnings = [
                w for w in (proposal.warnings or [])
                if not (isinstance(w, str) and "hora de dinar" in w)
            ] + lunch_warnings(current_activities, hour_names)
            conflicts = self._scheduler_engine.validate(self._build_schedule(current_activities))

        updated_metadata = dict(proposal.metadata or {})
        if newly_placed:
            updated_metadata["unscheduled_activities"] = [
                item for item in unscheduled_activities if item.get("id") != activity_id
            ]

        updated_proposal = ScheduleProposal(
            id=proposal.id,
            activities=current_activities,
            score=proposal.score,
            conflicts=conflicts,
            warnings=warnings,
            score_breakdown=getattr(proposal, "score_breakdown", None),
            metadata=updated_metadata,
        )
        self._redo_history.pop(proposal_id, None)
        self._move_history.setdefault(proposal_id, []).append(proposal)
        self._proposal_store[proposal_id] = updated_proposal
        self._persist_proposal_state(
            updated_proposal,
            self._load_snapshot().generation_stats,
            list((updated_proposal.metadata or {}).get("unscheduled_activities", [])),
        )

        return {
            "ok": True,
            "proposal": serialize_proposal(updated_proposal),
            "unscheduled_activities": updated_metadata.get("unscheduled_activities", []),
        }

    def _reflow_activity_list(
        self,
        activities: List[Activity],
        target: Activity,
        day: str,
        start: str,
        baseline_keys: set,
        locked_ids: Optional[set] = None,
    ) -> bool:
        locked_ids = set(locked_ids or ())
        original_positions = {item.id: (item.day, item.start) for item in activities}
        target.day = day
        target.start = start
        hour_names = self._time_labels.get("hour_names", [])
        day_names = self._time_labels.get("day_names", [])
        hour_index = {value: index for index, value in enumerate(hour_names)}
        visited = set()

        def blockers() -> List[Activity]:
            conflicts = [
                conflict for conflict in self._scheduler_engine.validate(self._build_schedule(activities))
                if self._conflict_key(conflict) not in baseline_keys
            ]
            ids = {
                blocker_id
                for conflict in conflicts
                for blocker_id in (conflict.activities or [])
                if blocker_id != target.id
            }
            return [
                item for item in activities
                if item.id in ids and item.id not in locked_ids and not getattr(item, "fixed", False)
            ]

        consecutive_pairs = self._resolve_consecutive_pairs(self._academic_data_repo.active_canonical_assignments())
        target_index = hour_index.get(start, 0)
        preferred_hours = (
            [hour_names[index] for index in range(target_index - 1, -1, -1)]
            + [hour_names[index] for index in range(target_index + 1, len(hour_names))]
        )
        # Les classes desplaçades no canvien mai de dia.
        candidate_hours = preferred_hours + [start]

        deadline = _time.monotonic() + self._REFLOW_SEARCH_TIME_S

        def search(depth: int = 0) -> bool:
            if _time.monotonic() > deadline:
                return False
            current_blockers = blockers()
            if not current_blockers:
                return True
            if depth >= len(activities):
                return False
            blocker = current_blockers[0]
            original = (blocker.day, blocker.start)
            # Si el bloc té parella (1Q/2Q o "Consecutiva amb"), es mou amb ell.
            blocker_links = [
                (partner, offset)
                for partner, offset in linked_partners(activities, blocker, hour_names, consecutive_pairs)
                if partner.id != target.id and partner.id not in locked_ids and not getattr(partner, "fixed", False)
            ]
            for candidate_day, candidate_hour in [(blocker.day, hour) for hour in candidate_hours]:
                if (candidate_day, candidate_hour) == original:
                    continue
                state_key = (blocker.id, candidate_day, candidate_hour, depth)
                if state_key in visited:
                    continue
                visited.add(state_key)
                blocker.day = candidate_day
                blocker.start = candidate_hour
                partners_before = move_linked(blocker_links, candidate_day, candidate_hour, hour_names)
                if search(depth + 1):
                    return True
                blocker.day, blocker.start = original
                for partner, _offset in blocker_links:
                    if partner.id in partners_before:
                        partner.day, partner.start = partners_before[partner.id]
            return False

        # Les restriccions no canvien durant la cerca: la configuració es
        # calcula un sol cop (abans es recalculava a cada pas de la cerca).
        with self._frozen_configuration():
            found = search()
        if found:
            return True
        for item in activities:
            item.day, item.start = original_positions[item.id]
        return False

    def swap_proposal_activities(
        self, proposal_id: str, activity_id_a: int, activity_id_b: int
    ) -> Dict[str, Any]:
        """Swap the day/start of two already-scheduled activities in a proposal."""
        proposal = self._proposal_store.get(proposal_id)
        if proposal is None:
            raise LookupError("proposal_not_found")

        current_activities = [
            Activity(
                id=activity.id,
                teacher=activity.teacher,
                subject=activity.subject,
                group=activity.group,
                room=activity.room,
                day=activity.day,
                start=activity.start,
                duration=activity.duration,
                fixed=bool(getattr(activity, "fixed", False)),
            )
            for activity in proposal.activities
        ]

        baseline_schedule = self._build_schedule(current_activities)
        baseline_conflicts = self._scheduler_engine.validate(baseline_schedule)
        baseline_keys = {self._conflict_key(conflict) for conflict in baseline_conflicts}

        activity_a = next((item for item in current_activities if item.id == activity_id_a), None)
        activity_b = next((item for item in current_activities if item.id == activity_id_b), None)

        if activity_a is None or activity_b is None:
            return {
                "ok": False,
                "error": "activity_not_found",
                "proposal": serialize_proposal(proposal),
            }

        activity_a.day, activity_b.day = activity_b.day, activity_a.day
        activity_a.start, activity_b.start = activity_b.start, activity_a.start

        candidate_schedule = self._build_schedule(current_activities)
        conflicts = self._scheduler_engine.validate(candidate_schedule)
        new_conflicts = [
            conflict
            for conflict in conflicts
            if self._conflict_key(conflict) not in baseline_keys
        ]

        if new_conflicts:
            activity_a.day, activity_b.day = activity_b.day, activity_a.day
            activity_a.start, activity_b.start = activity_b.start, activity_a.start
            return {
                "ok": False,
                "error": "validation_failed",
                "conflicts": serialize_conflicts(new_conflicts),
                "proposal": serialize_proposal(proposal),
            }

        updated_proposal = ScheduleProposal(
            id=proposal.id,
            activities=current_activities,
            score=proposal.score,
            conflicts=conflicts,
            warnings=proposal.warnings,
            score_breakdown=getattr(proposal, "score_breakdown", None),
            metadata=dict(proposal.metadata or {}),
        )
        self._move_history.setdefault(proposal_id, []).append(proposal)
        self._redo_history.pop(proposal_id, None)
        self._proposal_store[proposal_id] = updated_proposal
        self._persist_proposal_state(
            updated_proposal,
            self._load_snapshot().generation_stats,
            list((updated_proposal.metadata or {}).get("unscheduled_activities", [])),
        )

        return {
            "ok": True,
            "proposal": serialize_proposal(updated_proposal),
        }

    def undo_last_move(self, proposal_id: str) -> Dict[str, Any]:
        """Revert the last move/swap applied to a proposal."""
        if proposal_id not in self._proposal_store:
            raise LookupError("proposal_not_found")

        history = self._move_history.get(proposal_id)
        if not history:
            return {"ok": False, "error": "nothing_to_undo"}

        current_proposal = self._proposal_store[proposal_id]
        previous_proposal = history.pop()
        self._redo_history.setdefault(proposal_id, []).append(current_proposal)
        self._proposal_store[proposal_id] = previous_proposal
        self._persist_proposal_state(
            previous_proposal,
            self._load_snapshot().generation_stats,
            list((previous_proposal.metadata or {}).get("unscheduled_activities", [])),
        )

        return {
            "ok": True,
            "proposal": serialize_proposal(previous_proposal),
            "unscheduled_activities": list((previous_proposal.metadata or {}).get("unscheduled_activities", [])),
        }

    def redo_last_move(self, proposal_id: str) -> Dict[str, Any]:
        """Re-apply the last move/swap that was undone."""
        if proposal_id not in self._proposal_store:
            raise LookupError("proposal_not_found")

        redo_stack = self._redo_history.get(proposal_id)
        if not redo_stack:
            return {"ok": False, "error": "nothing_to_redo"}

        current_proposal = self._proposal_store[proposal_id]
        next_proposal = redo_stack.pop()
        self._move_history.setdefault(proposal_id, []).append(current_proposal)
        self._proposal_store[proposal_id] = next_proposal
        self._persist_proposal_state(
            next_proposal,
            self._load_snapshot().generation_stats,
            list((next_proposal.metadata or {}).get("unscheduled_activities", [])),
        )

        return {
            "ok": True,
            "proposal": serialize_proposal(next_proposal),
            "unscheduled_activities": list((next_proposal.metadata or {}).get("unscheduled_activities", [])),
        }

    def suggest_slots_for_unscheduled(
        self, proposal_id: str, activity_id: int, max_results: int = 3
    ) -> Dict[str, Any]:
        """Suggest slots where a currently-unscheduled (pending) activity
        could be placed, given the rest of the schedule already in place."""
        proposal = self._proposal_store.get(proposal_id)
        if proposal is None:
            raise LookupError("proposal_not_found")

        unscheduled = list((proposal.metadata or {}).get("unscheduled_activities", []))
        pending = next((item for item in unscheduled if item.get("id") == activity_id), None)
        if pending is None:
            return {"ok": False, "error": "activity_not_found"}

        current_activities = [
            Activity(
                id=activity.id,
                teacher=activity.teacher,
                subject=activity.subject,
                group=activity.group,
                room=activity.room,
                day=activity.day,
                start=activity.start,
                duration=activity.duration,
                fixed=bool(getattr(activity, "fixed", False)),
            )
            for activity in proposal.activities
        ]

        baseline_schedule = self._build_schedule(current_activities)
        baseline_conflicts = self._scheduler_engine.validate(baseline_schedule)
        baseline_keys = {self._conflict_key(conflict) for conflict in baseline_conflicts}

        target_activity = Activity(
            id=pending["id"],
            teacher=pending.get("teacher", ""),
            subject=pending.get("subject", ""),
            group=pending.get("group", ""),
            room=pending.get("room", ""),
            day="",
            start="",
            duration=pending.get("duration", 1),
        )

        suggestions = self._suggest_alternative_slots(
            current_activities, target_activity, set(), baseline_keys, max_results=max_results
        )

        return {"ok": True, "suggested_slots": suggestions}

    _MAKE_ROOM_BUDGET_SECONDS = 8.0
    _MAKE_ROOM_SOFT_CONFLICTS = {"group_conflict", "teacher_conflict", "room_conflict"}

    def _make_room_options(
        self, base_activities: List[Activity], target: Activity, max_results: int = 3
    ) -> List[Dict[str, Any]]:
        """Per a una classe sense franja: franges on només l'impedeixen 1 o 2 altres
        classes, i un lloc vàlid on moure-les. Només es toca el que es pot moure (ni
        classes fixes, ni parelles 1Q/2Q, ni activitats que no són classe), i només
        es proposa si TOT el resultat final queda sense cap conflicte nou."""
        started = _time.monotonic()
        day_names = self._time_labels.get("day_names", [])
        hour_names = self._time_labels.get("hour_names", [])
        length = max(int(target.duration or 1), 1)
        restricted = self._restricted_slots_for(target.teacher, target.group)
        by_id = {item.id: item for item in base_activities}

        def keys(activities: List[Activity]) -> set:
            return {
                self._conflict_key(conflict)
                for conflict in self._scheduler_engine.validate(self._build_schedule(activities))
            }

        baseline_keys = keys(base_activities)
        candidates: List[tuple] = []
        for day_position, day in enumerate(day_names):
            for position, start in enumerate(hour_names[:-1]):
                if (day, start) in restricted or position + length > len(hour_names) - 1:
                    continue
                placed = Activity(
                    id=target.id, teacher=target.teacher, subject=target.subject, group=target.group,
                    room=target.room, day=day, start=start, duration=target.duration,
                )
                new = [
                    conflict
                    for conflict in self._scheduler_engine.validate(self._build_schedule(base_activities + [placed]))
                    if self._conflict_key(conflict) not in baseline_keys
                ]
                if not new or any(conflict.type not in self._MAKE_ROOM_SOFT_CONFLICTS for conflict in new):
                    continue  # lliure (ja es suggereix a part) o impossible de resoldre movent altres
                blocker_ids = {i for conflict in new for i in (conflict.activities or []) if i != target.id}
                blockers = [by_id[i] for i in blocker_ids if i in by_id]
                if not blockers or len(blockers) != len(blocker_ids) or len(blockers) > 2:
                    continue
                if any(
                    item.fixed
                    or is_non_class_subject(item.subject)
                    or quarter_suffix(item.subject) is not None
                    or quarter_suffix(item.group) is not None
                    for item in blockers
                ):
                    continue
                candidates.append((len(blockers), day_position, position, placed, blockers))
        candidates.sort(key=lambda item: item[:3])

        options: List[Dict[str, Any]] = []
        for _count, _day_position, _position, placed, blockers in candidates[:12]:
            if _time.monotonic() - started > self._MAKE_ROOM_BUDGET_SECONDS:
                break
            blocker_ids = {item.id for item in blockers}
            working = [item for item in base_activities if item.id not in blocker_ids] + [placed]
            moves: List[Dict[str, Any]] = []
            feasible = True
            for blocker in blockers:
                free = Activity(
                    id=blocker.id, teacher=blocker.teacher, subject=blocker.subject, group=blocker.group,
                    room=blocker.room, day="", start="", duration=blocker.duration,
                )
                alternatives = self._suggest_alternative_slots(
                    working, free, {(blocker.day, blocker.start)}, keys(working), max_results=1
                )
                if not alternatives:
                    feasible = False
                    break
                destination = alternatives[0]
                working.append(
                    Activity(
                        id=blocker.id, teacher=blocker.teacher, subject=blocker.subject, group=blocker.group,
                        room=blocker.room, day=destination["day"], start=destination["start"],
                        duration=blocker.duration,
                    )
                )
                moves.append(
                    {
                        "activity_id": blocker.id,
                        "subject": blocker.subject,
                        "group": blocker.group,
                        "teacher": blocker.teacher,
                        "from": {"day": blocker.day, "start": blocker.start},
                        "to": destination,
                    }
                )
            if not feasible or any(key not in baseline_keys for key in keys(working)):
                continue
            options.append({"day": placed.day, "start": placed.start, "moves": moves})
            if len(options) >= max_results:
                break
        return options

    def suggest_make_room_for_unscheduled(
        self, proposal_id: str, activity_id: int, max_results: int = 3
    ) -> Dict[str, Any]:
        """Opcions per ubicar una classe pendent movent-ne 1 o 2 d'altres."""
        proposal = self._proposal_store.get(proposal_id)
        if proposal is None:
            raise LookupError("proposal_not_found")
        unscheduled = list((proposal.metadata or {}).get("unscheduled_activities", []))
        pending = next((item for item in unscheduled if item.get("id") == activity_id), None)
        if pending is None:
            return {"ok": False, "error": "activity_not_found"}
        current = [
            Activity(
                id=item.id, teacher=item.teacher, subject=item.subject, group=item.group, room=item.room,
                day=item.day, start=item.start, duration=item.duration, fixed=bool(getattr(item, "fixed", False)),
            )
            for item in proposal.activities
        ]
        target = Activity(
            id=pending["id"], teacher=pending.get("teacher", ""), subject=pending.get("subject", ""),
            group=pending.get("group", ""), room=pending.get("room", ""), day="", start="",
            duration=pending.get("duration", 1),
        )
        return {"ok": True, "options": self._make_room_options(current, target, max_results=max_results)}

    def _scheduled_to_activity(
        self,
        scheduled_activity: Any,
        day_names: List[str],
        hour_names: List[str],
    ) -> Activity:
        metadata = scheduled_activity.teaching_block.metadata or {}
        return Activity(
            id=metadata.get(
                "assignment_id",
                zlib.crc32(
                    f"{scheduled_activity.teaching_block.id}|{scheduled_activity.day}|{scheduled_activity.start_timeslot.period}".encode(
                        "utf-8"
                    )
                ),
            ),
            teacher=scheduled_activity.teacher_id or metadata.get("teacher", ""),
            subject=metadata.get("subject") or metadata.get("subject_id") or scheduled_activity.teaching_block.id,
            group=scheduled_activity.group_id or metadata.get("group", ""),
            room=scheduled_activity.room_id or metadata.get("room", ""),
            day=day_names[scheduled_activity.day] if scheduled_activity.day < len(day_names) else f"Day {scheduled_activity.day}",
            start=hour_names[scheduled_activity.start_timeslot.period]
            if scheduled_activity.start_timeslot.period < len(hour_names)
            else f"Period {scheduled_activity.start_timeslot.period}",
            duration=scheduled_activity.duration,
            fixed=bool(getattr(scheduled_activity.teaching_block, "fixed", False)),
        )

    def _merge_fixed_activities_into_proposal(
        self,
        proposal: ScheduleProposal,
        payload: Dict[str, Any],
        fixed_activities: List[Activity],
        day_names: List[str],
        hour_names: List[str],
    ) -> ScheduleProposal:
        scheduled_activities = (proposal.metadata or {}).get("scheduled_activities", [])
        generated_activities = [self._scheduled_to_activity(activity, day_names, hour_names) for activity in scheduled_activities]
        full_schedule = Schedule()
        merged_activities = list(fixed_activities) + generated_activities
        for activity in merged_activities:
            full_schedule.add(activity)
        group_restrictions = self._academic_data_repo.active_group_restrictions()
        full_schedule.configuration = {
            "day_names": day_names,
            "split_groups": {
                (group.get("name") or "").strip()
                for group in self._academic_data_repo.list_groups()
                if group.get("is_split")
            },
            "group_time_window_constraints": self._build_group_time_window_constraints(group_restrictions, hour_names),
            "group_max_days_constraints": self._build_group_max_days_constraints(group_restrictions),
            "group_min_daily_hours_constraints": self._build_group_min_daily_hours_constraints(group_restrictions),
        }

        updated_metadata = dict(proposal.metadata or {})
        updated_metadata["unscheduled_activities"] = self._build_unscheduled_activities(payload, merged_activities)

        return ScheduleProposal(
            id=proposal.id,
            activities=merged_activities,
            score=proposal.score,
            warnings=proposal.warnings,
            conflicts=self._scheduler_engine.validate(full_schedule),
            score_breakdown=proposal.score_breakdown,
            metadata=updated_metadata,
        )

    def _build_unscheduled_activities(
        self,
        payload: Dict[str, Any],
        activities: List[Activity],
    ) -> List[Dict[str, Any]]:
        scheduled_ids = {activity.id for activity in activities}
        unscheduled = []

        for block in payload["floating_blocks"]:
            metadata = block.metadata or {}
            assignment_id = metadata.get("assignment_id")
            if assignment_id in scheduled_ids:
                continue

            unscheduled.append(
                {
                    "id": assignment_id,
                    "teacher": metadata.get("teacher", ""),
                    "subject": metadata.get("subject", block.id),
                    "group": metadata.get("group", ""),
                    "room": metadata.get("room", ""),
                    "duration": block.duration_blocks or 0,
                    "reason": "No s'ha trobat cap franja compatible amb la proposta actual.",
                }
            )

        return sorted(unscheduled, key=lambda activity: activity["id"])

    def _build_locked_placements(self, locked_group_names: set) -> Dict[Tuple[str, str, str], Tuple[str, str]]:
        """Retorna un mapa (grup, assignatura, professor) normalitzats -> (dia, hora)
        amb la posició ACTUAL de cada activitat de l'horari actiu que pertany a un
        grup bloquejat, per poder-la injectar com a fixed_day/fixed_start abans de
        tornar a generar."""
        placements: Dict[Tuple[str, str, str], Tuple[str, str]] = {}
        if not locked_group_names or self._working_timetable_repo is None:
            return placements

        active_schedule = self._load_snapshot().active_schedule
        for entry in active_schedule:
            entry_groups = group_names(entry.get("group"))
            if not entry_groups:
                continue
            day = entry.get("day")
            start = entry.get("start")
            if not day or not start:
                continue
            subject_key = normalize_group_name(entry.get("subject"))
            teacher_key = normalize_group_name(entry.get("teacher"))
            for entry_group in entry_groups:
                if entry_group in locked_group_names:
                    placements[(entry_group, subject_key, teacher_key)] = (day, start)
        return placements

    def _apply_locked_placement(
        self,
        assignment: Dict[str, Any],
        locked_group_names: set,
        locked_placements: Dict[Tuple[str, str, str], Tuple[str, str]],
    ) -> Dict[str, Any]:
        """Si l'assignació pertany a un grup bloquejat i en coneixem la posició
        actual, retorna una còpia de l'assignació amb fixed_day/fixed_start
        omplerts amb aquesta posició. Si no, retorna l'assignació original sense
        modificar."""
        if not locked_group_names:
            return assignment

        assignment_groups = group_names(assignment.get("group"))
        if not assignment_groups:
            return assignment

        subject_key = normalize_group_name(assignment.get("subject"))
        teacher_key = normalize_group_name(assignment.get("teacher"))
        for assignment_group in assignment_groups:
            if assignment_group not in locked_group_names:
                continue
            placement = locked_placements.get((assignment_group, subject_key, teacher_key))
            if placement is not None:
                locked_assignment = dict(assignment)
                locked_assignment["fixed_day"], locked_assignment["fixed_start"] = placement
                return locked_assignment
        return assignment

    # Cap grup pot tenir un forat de 2 o més franges en un dia, excepte 1r COM
    # els dimecres (dinar enmig de la jornada). Mateixa regla que al solver.
    _GROUP_GAP_EXCEPTIONS = {("1r com", "dimecres")}

    def _group_gap_violations(self, activities: List[Activity]) -> int:
        """Nombre de (grup, dia) amb més d'1 franja buida entre la primera i l'última classe."""
        hour_names = [str(name or "").strip() for name in (self._time_labels.get("hour_names") or [])]
        occupied: Dict[tuple, set] = {}
        for activity in activities:
            start = str(activity.start or "").strip()
            if not activity.group or start not in hour_names:
                continue
            first = hour_names.index(start)
            for group in group_names(activity.group) or (activity.group,):
                key = (str(group).strip().casefold(), str(activity.day or "").strip().casefold())
                occupied.setdefault(key, set()).update(range(first, first + int(activity.duration or 0)))
        violations = 0
        for key, slots in occupied.items():
            if key in self._GROUP_GAP_EXCEPTIONS:
                continue
            if max(slots) - min(slots) + 1 - len(slots) > 1:
                violations += 1
        return violations

    # L'únic grup que ha de tenir descans sí o sí (dies de 3 h o més de classe).
    _BREAK_REQUIRED_GROUPS = ("pfi", "1r apgi", "2n apgi", "1r com", "2n com")
    _BREAK_MIN_CLASS_SLOTS = 7  # més de 3 h seguides

    def _missing_break_warnings(self, activities: List[Activity]) -> List[str]:
        """Avisos dels dies de PFI amb 3 h o més de classe sense cap franja de descans."""
        hour_names = [str(name or "").strip() for name in (self._time_labels.get("hour_names") or [])]
        occupied: Dict[tuple, set] = {}
        for activity in activities:
            start = str(activity.start or "").strip()
            group = str(activity.group or "").strip().casefold()
            if group not in self._BREAK_REQUIRED_GROUPS or start not in hour_names:
                continue
            if is_non_lective_tutoria(activity.subject, activity.group):
                continue
            first = hour_names.index(start)
            occupied.setdefault((activity.group, activity.day), set()).update(
                range(first, first + int(activity.duration or 0))
            )
        warnings: List[str] = []
        for (group, day), slots in sorted(occupied.items(), key=lambda item: item[0]):
            if len(slots) >= self._BREAK_MIN_CLASS_SLOTS and max(slots) - min(slots) + 1 == len(slots):
                warnings.append(f"{group} {day}: sense descans (hi ha {len(slots) / 2:g} h de classe seguides).")
        return warnings

    @staticmethod
    def _coordination_unplanned_warnings(report: Dict[str, Any]) -> List[str]:
        """Avisos (text) de les reunions de coordinació que no s'han pogut planificar."""
        warnings: List[str] = []
        for item in (report or {}).get("unplanned", []):
            name = item.get("name") or "?"
            members = ", ".join(str(member) for member in item.get("members") or [])
            if item.get("reason") == "professor_desconegut":
                warnings.append(
                    f"Reunió de coordinació «{name}» sense planificar: professor desconegut ({members})."
                )
            elif item.get("reason") == "not_fixed_coordination":
                warnings.append(
                    f"Reunió de coordinació «{name}» no planificada: les coordinacions fixes "
                    "disponibles són Gràfic, PFI i COM."
                )
            else:
                warnings.append(
                    f"Reunió de coordinació «{name}» sense planificar: no hi ha cap franja lliure "
                    f"comuna per a {members} dins el dia i la franja indicats."
                )
        return warnings

    def _plan_coordination_meeting_activities(
        self,
        blocked_activities: List[ScheduledActivity],
        day_names: List[str],
        hour_names: List[str],
    ) -> Tuple[List[ScheduledActivity], Dict[str, Any]]:
        """Planifica les reunions de coordinació conjuntes de les dades
        acadèmiques i les retorna com a activitats fixes (una per reunió, amb
        tots els assistents). Retorna també un informe amb el que s'ha
        planificat i el que no s'ha pogut (professor desconegut o sense franja
        comuna), perquè res no desaparegui en silenci."""
        report: Dict[str, Any] = {"planned": [], "unplanned": []}
        meetings = [m for m in self._academic_data_repo.list_coordination_meetings() if m.get("active", True)]
        if not meetings:
            return [], report

        known = {
            str(teacher.get("name") or "").strip().casefold(): str(teacher.get("name") or "").strip()
            for teacher in self._academic_data_repo.list_teachers()
            if teacher.get("active", True) and teacher.get("name")
        }
        blocked_by_teacher: Dict[str, set] = {}
        for blocked in blocked_activities:
            for name in teacher_names(blocked.teacher_id):
                blocked_by_teacher.setdefault(name.casefold(), set()).add(
                    (blocked.day, blocked.start_timeslot.period)
                )

        valid: List[Dict[str, Any]] = []
        for meeting in meetings:
            members = [meeting.get("coordinator"), *(meeting.get("participants") or [])]
            missing = [name for name in members if name and str(name).strip().casefold() not in known]
            if missing:
                report["unplanned"].append(
                    {"name": meeting.get("name"), "reason": "professor_desconegut", "members": missing}
                )
            elif " ".join(str(meeting.get("name") or "").split()).casefold() not in _FIXED_COORDINATION_MEETINGS:
                report["unplanned"].append(
                    {
                        "name": meeting.get("name"),
                        "reason": "not_fixed_coordination",
                        "members": [str(name).strip() for name in members if name and str(name).strip()],
                    }
                )
            else:
                valid.append({
                    **meeting,
                    "preferred_day": "Dimecres",
                    "window_start": "8:00",
                    "window_end": "13:00",
                })

        planned, unplanned = plan_meetings(valid, blocked_by_teacher, day_names, hour_names)
        report["unplanned"].extend(unplanned)

        activities: List[ScheduledActivity] = []
        for item in planned:
            teacher = ", ".join(known[name.casefold()] for name in item["members"])
            metadata = {
                "subject": item["subject"],
                "group": "",
                "teacher": teacher,
                "coordination_meeting": item["name"],
            }
            teaching_block = TeachingBlock(
                id=f"fixed-coordination-{item['name']}",
                duration=item["hours"],
                order=0,
                duration_blocks=item["blocks"],
                preferred_room_id="",
                preferred_teacher_id=teacher,
                fixed=True,
                fixed_day=item["day"],
                fixed_start=item["start"],
                metadata=metadata,
            )
            activities.append(
                ScheduledActivity(
                    teaching_block=teaching_block,
                    day=item["day_index"],
                    start_timeslot=TimeSlot(day=item["day_index"], period=item["start_index"]),
                    duration=item["blocks"],
                    room_id="",
                    teacher_id=teacher,
                    group_id="",
                    metadata=metadata,
                )
            )
            report["planned"].append(
                {
                    "name": item["name"],
                    "teachers": teacher,
                    "day": item["day"],
                    "start": item["start"],
                    "hours": item["hours"],
                    "within_preferred_window": item["within_preferred_window"],
                    "consecutive_series": item["consecutive_series"],
                }
            )
        return activities, report

    def _build_fixed_activity_from_assignment(
        self, assignment: Dict[str, Any], day_index: int, hour_index: int
    ) -> ScheduledActivity:
        subject = str(assignment["subject"])
        group = str(assignment["group"])
        teacher = str(assignment["teacher"])
        weekly_hours = float(assignment["weekly_hours"])
        duration_blocks = max(int(round(weekly_hours * 2)), 1)
        metadata = {
            "subject": subject,
            "group": group,
            "teacher": teacher,
        }
        teaching_block = TeachingBlock(
            id=f"fixed-{teacher}-{subject}-{group}",
            duration=weekly_hours,
            order=0,
            duration_blocks=duration_blocks,
            preferred_room_id=assignment.get("preferred_room", "") or "",
            preferred_teacher_id=teacher,
            fixed=True,
            fixed_day=str(assignment.get("fixed_day") or "") or None,
            fixed_start=str(assignment.get("fixed_start") or "") or None,
            metadata=metadata,
        )
        return ScheduledActivity(
            teaching_block=teaching_block,
            day=day_index,
            start_timeslot=TimeSlot(day=day_index, period=hour_index),
            duration=duration_blocks,
            room_id=assignment.get("preferred_room", "") or "",
            teacher_id=teacher,
            group_id=group,
            metadata=metadata,
        )

    # Grups de tarda (els mateixos que fan servir els descansos) i hora mínima d'inici.
    _AFTERNOON_GROUPS = ("Comú", "GP", "GI")
    _AFTERNOON_EARLIEST_START_MINUTES = 15 * 60

    def _build_group_time_window_constraints(
        self,
        group_restrictions: List[Dict[str, Any]],
        hour_names: List[str],
    ) -> Dict[str, Any]:
        constraints: Dict[str, Any] = {}

        for restriction in group_restrictions:
            group_name = (restriction.get("group") or "").strip()
            if not group_name:
                continue

            start_minutes = self._parse_time_to_minutes(restriction.get("daily_start_time"), hour_names)
            end_minutes = self._parse_time_to_minutes(restriction.get("daily_max_end_time"), hour_names)

            if start_minutes is None or end_minutes is None:
                preferred_slots = restriction.get("preferred_availability") or []
                preferred_minutes: List[int] = []
                for slot in preferred_slots:
                    _, _, slot_time = str(slot).partition("-")
                    minutes = self._parse_time_to_minutes(slot_time, hour_names)
                    if minutes is not None:
                        preferred_minutes.append(minutes)
                if preferred_minutes:
                    start_minutes = min(preferred_minutes)
                    end_minutes = max(preferred_minutes)

            default_window = None
            if start_minutes is not None or end_minutes is not None:
                if start_minutes is None:
                    start_minutes = 0
                if end_minutes is None:
                    end_minutes = 24 * 60
                if start_minutes > end_minutes:
                    start_minutes, end_minutes = end_minutes, start_minutes
                default_window = (start_minutes, end_minutes)

            by_day: Dict[str, Tuple[int, int]] = {}
            daily_windows = restriction.get("daily_windows") or {}
            if isinstance(daily_windows, dict):
                for day_name, day_window in daily_windows.items():
                    if not isinstance(day_window, dict):
                        continue
                    day_start = self._parse_time_to_minutes(day_window.get("start"), hour_names)
                    day_end = self._parse_time_to_minutes(day_window.get("end"), hour_names)
                    # Si només s'ha omplert un dels dos camps per a aquest dia
                    # (p.ex. només "Final"), l'altre hereta el valor general
                    # (daily_start_time/daily_max_end_time); si tampoc n'hi
                    # ha, es tracta com "sense límit" per aquell costat (0 =
                    # sense límit d'inici, fi del dia = sense límit de final)
                    # en lloc de descartar tota l'excepció d'aquell dia.
                    if day_start is None:
                        day_start = start_minutes if start_minutes is not None else 0
                    if day_end is None:
                        day_end = end_minutes if end_minutes is not None else 24 * 60
                    if day_start > day_end:
                        day_start, day_end = day_end, day_start
                    by_day[str(day_name)] = (day_start, day_end)

            if default_window is None and not by_day:
                continue

            constraints[group_name.upper()] = {"default": default_window, "by_day": by_day}

        # Els grups de tarda no poden començar abans de les 15:00, tinguin o no
        # restriccions desades (i encara que les desades diguin una hora més
        # aviat). Es combina amb la finestra pròpia del grup: mai la fa més ampla.
        earliest = self._AFTERNOON_EARLIEST_START_MINUTES
        for afternoon_group in self._AFTERNOON_GROUPS:
            key = afternoon_group.upper()  # mateixa clau que fa servir la resta del constructor
            entry = constraints.get(key)
            if entry is None:
                constraints[key] = {"default": (earliest, 24 * 60), "by_day": {}}
                continue
            default = entry.get("default")
            entry["default"] = (
                (earliest, 24 * 60)
                if default is None
                else (max(default[0], earliest), max(default[1], earliest))
            )
            entry["by_day"] = {
                day: (max(window[0], earliest), max(window[1], earliest))
                for day, window in (entry.get("by_day") or {}).items()
            }

        return constraints

    def _build_group_min_daily_hours_constraints(
        self,
        group_restrictions: List[Dict[str, Any]],
    ) -> Dict[str, float]:
        constraints: Dict[str, float] = {}
        for restriction in group_restrictions:
            group_name = (restriction.get("group") or "").strip()
            raw = restriction.get("minimum_daily_hours")
            if not group_name or raw in (None, ""):
                continue
            try:
                hours = float(str(raw).replace(",", "."))
            except (TypeError, ValueError):
                continue
            if hours > 0:
                constraints[group_name.upper()] = hours
        return constraints

    def _build_group_max_days_constraints(
        self,
        group_restrictions: List[Dict[str, Any]],
    ) -> Dict[str, int]:
        constraints: Dict[str, int] = {}

        for restriction in group_restrictions:
            group_name = (restriction.get("group") or "").strip()
            if not group_name:
                continue

            raw_max_days = restriction.get("max_days")
            if raw_max_days is None or raw_max_days == "":
                continue

            try:
                max_days = int(raw_max_days)
            except (TypeError, ValueError):
                continue

            if max_days <= 0:
                continue

            constraints[group_name.upper()] = max_days

        return constraints

    def _order_requirements_by_scarce_days(
        self,
        requirements: List[TeachingRequirement],
        blocked_activities: List[ScheduledActivity],
        max_days_teacher_names: set,
    ) -> List[TeachingRequirement]:
        """Prioritza franges escasses dels professors amb un màxim de dies."""
        teacher_blocked: Dict[str, set] = {}
        group_blocked: Dict[str, set] = {}
        for activity in blocked_activities:
            if not (activity.metadata or {}).get("synthetic"):
                continue
            slot = (activity.day, activity.start_timeslot.period)
            for teacher in teacher_names(activity.teacher_id):
                teacher_blocked.setdefault(teacher.casefold(), set()).add(slot)
            for group in group_names(activity.group_id):
                group_blocked.setdefault(group.casefold(), set()).add(slot)

        periods_per_day = self._school_calendar.periods_per_day

        def available_days(requirement: TeachingRequirement) -> int:
            teachers = [name.casefold() for name in teacher_names(requirement.teacher_id)]
            if not any(name in max_days_teacher_names for name in teachers):
                return 99
            groups = [name.casefold() for name in (group_names(requirement.group_id) or [requirement.group_id])]
            blocked: set = set()
            for name in teachers:
                blocked |= teacher_blocked.get(name, set())
            for name in groups:
                blocked |= group_blocked.get(name, set())
            lengths = [length for length in (requirement.allowed_session_lengths or []) if length and length > 0]
            needed = max(1, hours_to_blocks(min(lengths or [requirement.min_block_duration])))
            days = 0
            for day in self._school_calendar.days:
                free_run = 0
                for period in range(periods_per_day):
                    free_run = 0 if (day, period) in blocked else free_run + 1
                    if free_run >= needed:
                        days += 1
                        break
            return days

        def joint_groups(requirement: TeachingRequirement) -> int:
            return len(group_names(requirement.group_id) or [requirement.group_id])

        keyed = [
            (
                (
                    0 if requirement.preferred_rooms else 1,  # amb aula assignada (Taller) primer
                    requirement.priority,
                    available_days(requirement),
                    -joint_groups(requirement),
                    position,
                ),
                requirement,
            )
            for position, requirement in enumerate(requirements)
        ]
        return [requirement for _, requirement in sorted(keyed, key=lambda item: item[0])]

    # Professorat de jornada completa: el dia (primera a última activitat, dinar
    # inclòs) no pot passar de 9 h. Un "Màx. hores/dia" explícit del professor
    # té prioritat; la resta de professors no tenen límit.
    _FULL_TIME_MIN_PCT = 95.0
    _FULL_TIME_MAX_SPAN_HOURS = 9.0
    # Màxim absolut d'amplada del dia per a TOT el professorat: mai es pot superar.
    _TEACHER_HARD_SPAN_HOURS = 12.0
    # Dies per setmana en què es pot superar l'amplada habitual (9 h), sempre sense passar de 12 h.
    _TEACHER_MAX_LONG_DAYS = 2
    # False: l'amplada és una preferència forta (mai deixa una classe sense col·locar).
    # True: límit estricte (pot deixar classes sense col·locar si no hi caben).
    _TEACHER_MAX_SPAN_STRICT = False

    def _build_teacher_max_span_constraints(
        self, teacher_restrictions: List[Dict[str, Any]]
    ) -> Dict[str, int]:
        constraints: Dict[str, int] = {}
        split_shift = split_shift_teacher_names(self._academic_data_repo.list_teachers())
        for teacher in self._academic_data_repo.list_teachers():
            try:
                pct = float(teacher.get("dedication_pct") or 0)
            except (TypeError, ValueError):
                continue
            name = str(teacher.get("name") or "").strip().casefold()
            if name and name not in split_shift and pct >= self._FULL_TIME_MIN_PCT:
                constraints[name] = int(self._FULL_TIME_MAX_SPAN_HOURS * 2)
        for restriction in teacher_restrictions:
            raw = restriction.get("max_hours_per_day")
            if raw in (None, ""):
                continue
            try:
                slots = int(round(float(raw) * 2))
            except (TypeError, ValueError):
                continue
            if slots <= 0:
                continue
            for name in teacher_names(restriction.get("teacher")):
                constraints[name.casefold()] = slots
        return constraints

    def _build_teacher_max_days_constraints(
        self,
        teacher_restrictions: List[Dict[str, Any]],
        key: str = "max_days",
    ) -> Dict[str, int]:
        constraints: Dict[str, int] = {}

        for restriction in teacher_restrictions:
            teacher_names_list = teacher_names(restriction.get("teacher"))
            raw_max_days = restriction.get(key)
            if not teacher_names_list or raw_max_days in (None, ""):
                continue

            try:
                max_days = int(raw_max_days)
            except (TypeError, ValueError):
                continue

            if max_days <= 0:
                continue

            for teacher_name in teacher_names_list:
                constraints[teacher_name.casefold()] = max_days

        return constraints

    def _parse_time_to_minutes(self, value: Any, hour_names: List[str]) -> Optional[int]:
        if value is None:
            return None

        if isinstance(value, datetime):
            value = value.time()
        if isinstance(value, time):
            return value.hour * 60 + value.minute

        if isinstance(value, (int, float)) and not isinstance(value, bool):
            numeric_value = float(value)
            if 0 <= numeric_value < 1:
                return round(numeric_value * 24 * 60) % (24 * 60)
            if numeric_value.is_integer():
                index = int(numeric_value)
                if 0 <= index < len(hour_names):
                    return self._parse_time_to_minutes(hour_names[index], hour_names)

        text = str(value).strip()
        if not text:
            return None

        if ":" in text:
            parts = text.split(":")
            try:
                return int(parts[0]) * 60 + int(parts[1])
            except ValueError:
                return None

        if text.isdigit() and hour_names:
            index = int(text)
            if 0 <= index < len(hour_names):
                return self._parse_time_to_minutes(hour_names[index], hour_names)

        return None

    def _build_requirement_from_assignment(
        self,
        index: int,
        assignment: Dict[str, Any],
        restricted_teacher_names: set[str],
        restricted_group_names: set[str],
        max_days_teacher_names: Optional[set[str]] = None,
    ) -> TeachingRequirement:
        teacher = str(assignment.get("teacher", ""))
        teacher_list = teacher_names(teacher)
        subject = str(assignment.get("subject", ""))
        group = str(assignment.get("group", ""))
        weekly_hours = float(assignment.get("weekly_hours", 0.0) or 0.0)
        preferred_room = str(assignment.get("preferred_room", "") or "")
        allow_half_hour_blocks = bool(assignment.get("allow_half_hour_blocks", False))

        has_teacher_restrictions = bool(set(teacher_list).intersection(restricted_teacher_names))
        has_group_restrictions = group in restricted_group_names
        # Es col·loquen primer (prioritat 1) les assignatures amb aula
        # assignada i les de professors amb màxim de dies permesos.
        has_assigned_room = bool(preferred_room.strip())
        has_teacher_max_days = bool(
            max_days_teacher_names
            and {name.casefold() for name in teacher_list} & max_days_teacher_names
        )

        max_days_value = (
            assignment.get("max_days")
            if assignment.get("max_days") not in (None, "")
            else assignment.get("max_distribution_days")
        )
        if max_days_value in (None, ""):
            max_days_value = assignment.get("max_session_days")

        allowed_session_lengths = assignment.get("allowed_session_lengths") or []
        if max_days_value in (None, "") and allowed_session_lengths:
            try:
                max_days_value = len(SessionDecomposer().decompose(weekly_hours, allowed_session_lengths))
            except SessionDecompositionError:
                max_days_value = 1

        return TeachingRequirement(
            id=str(assignment.get("canonical_key") or assignment.get("id") or f"assignment-{index}"),
            group_id=group,
            subject_id=subject,
            teacher_id=teacher_label(teacher_list or teacher),
            weekly_hours=weekly_hours,
            min_days=int(assignment.get("min_days") or assignment.get("min_distribution_days") or 1),
            max_days=int(max_days_value if max_days_value not in (None, "") else 1),
            min_block_duration=float(assignment.get("min_block_duration") or 0.5),
            max_consecutive_hours=float(assignment.get("max_consecutive_hours") or weekly_hours or 0.5),
            allow_half_hour_blocks=allow_half_hour_blocks,
            min_distribution_days=assignment.get("min_distribution_days"),
            max_distribution_days=assignment.get("max_distribution_days"),
            allowed_session_lengths=allowed_session_lengths,
            preferred_rooms=[preferred_room] if preferred_room else [],
            fixed_teacher=has_teacher_restrictions,
            priority=(
                1
                if has_teacher_restrictions or has_group_restrictions or has_assigned_room or has_teacher_max_days
                else int(assignment.get("priority") or 2)
            ),
            fixed_day=assignment.get("fixed_day") or None,
            fixed_start=assignment.get("fixed_start") or None,
            preferred_days=self._preferred_days_for(assignment),
        )

    def _preferred_days_for(self, assignment: Dict[str, Any]) -> Optional[str]:
        explicit = str(assignment.get("preferred_day") or "").strip()
        if explicit.casefold() == "cap":
            return None
        return explicit or None

    def _apply_ed_absence_teaching_preferences(
        self,
        requirements: List[TeachingRequirement],
        teacher_restrictions: List[Dict[str, Any]],
        day_names: List[str],
        hour_names: List[str],
    ) -> None:
        if self._academic_data_repo is None:
            return

        ed_directors: Dict[str, str] = {}
        for teacher in self._academic_data_repo.list_teachers():
            name = str(teacher.get("name") or "").strip()
            first_name = name.split(maxsplit=1)[0].casefold() if name else ""
            if (
                str(teacher.get("coordination_name") or "").strip().casefold() == "ed"
                and first_name in {"eli", "cristina"}
            ):
                ed_directors[first_name] = name
        if set(ed_directors) != {"eli", "cristina"}:
            return

        usable_hours = {
            str(hour).strip().casefold()
            for hour in hour_names[: self._school_calendar.periods_per_day]
            if str(hour).strip()
        }
        if not usable_hours:
            return

        day_lookup = {str(day).strip().casefold(): str(day).strip() for day in day_names}
        hour_lookup = {str(hour).strip().casefold(): str(hour).strip() for hour in hour_names}
        unavailable_by_teacher: Dict[str, Dict[str, set[str]]] = {}
        for restriction in teacher_restrictions:
            names = teacher_names(restriction.get("teacher") or "")
            for teacher_name in names:
                blocked_by_day = unavailable_by_teacher.setdefault(
                    teacher_name.strip().casefold(), {}
                )
                for slot in restriction.get("unavailable_slots") or []:
                    text = str(slot).strip()
                    day, separator, hour = text.rpartition(" ")
                    if not separator:
                        day, separator, hour = text.rpartition("-")
                    day_key = day_lookup.get(day.strip().casefold())
                    hour_key = hour_lookup.get(hour.strip().casefold())
                    if separator and day_key and hour_key:
                        blocked_by_day.setdefault(day_key.casefold(), set()).add(
                            hour_key.casefold()
                        )

        preferred_by_teacher: Dict[str, List[str]] = {}
        for absent_first_name, other_first_name in (
            ("eli", "cristina"),
            ("cristina", "eli"),
        ):
            absent_teacher = ed_directors[absent_first_name].casefold()
            other_teacher = ed_directors[other_first_name].casefold()
            blocked_by_day = unavailable_by_teacher.get(absent_teacher, {})
            absent_days = [
                day
                for day in day_names
                if usable_hours <= blocked_by_day.get(str(day).strip().casefold(), set())
            ]
            if absent_days:
                preferred_by_teacher[other_teacher] = absent_days

        for requirement in requirements:
            requirement_teachers = {
                name.strip().casefold() for name in teacher_names(requirement.teacher_id)
            }
            preferred_days = [
                day
                for teacher_name in requirement_teachers
                for day in preferred_by_teacher.get(teacher_name, [])
            ]
            if not preferred_days:
                continue

            existing_days = [
                item.strip()
                for item in re.split(r"[,;/+]", requirement.preferred_days or "")
                if item.strip()
            ]
            seen = {day.casefold() for day in existing_days}
            for day in preferred_days:
                if day.casefold() not in seen:
                    existing_days.append(day)
                    seen.add(day.casefold())
            requirement.preferred_days = ", ".join(existing_days)

    def _expand_preferred_availability_to_blocked_slots(
        self,
        preferred_slots: List[Any],
        day_names: List[str],
        hour_names: List[str],
    ) -> List[str]:
        """`preferred_availability` és una llista blanca (p.ex. "Dilluns-09:00")
        amb les úniques franges en què algú està disponible — a diferència
        d'`unavailable_slots`, que és una llista negra. Perquè el generador
        respecti de veritat aquesta restricció (i no només l'usi per prioritzar),
        cal bloquejar totes les franges de la setmana que NO hi apareixen.
        Si la llista és buida, no es bloqueja res (no hi ha restricció)."""
        day_lookup = {str(day).casefold(): str(day) for day in day_names}
        hour_lookup = {str(hour).casefold(): str(hour) for hour in hour_names}
        allowed_pairs: set[Tuple[str, str]] = set()
        for slot in preferred_slots:
            text = str(slot).strip()
            day_label, separator, hour_label = text.partition("-")
            if not separator:
                day_label, separator, hour_label = text.rpartition(" ")
            if not separator:
                continue
            normalized_day = day_lookup.get(day_label.strip().casefold())
            normalized_hour = hour_lookup.get(hour_label.strip().casefold())
            if normalized_day and normalized_hour:
                allowed_pairs.add((normalized_day, normalized_hour))

        if not allowed_pairs:
            return []

        blocked_labels: List[str] = []
        for day_label in day_names:
            for hour_label in hour_names:
                if (day_label, hour_label) not in allowed_pairs:
                    blocked_labels.append(f"{day_label} {hour_label}")
        return blocked_labels

    def _build_blocked_activities_from_restrictions(
        self,
        teacher_restrictions: List[Dict[str, Any]],
        group_restrictions: List[Dict[str, Any]],
    ) -> List[ScheduledActivity]:
        day_names = self._time_labels.get("day_names", [])
        hour_names = self._time_labels.get("hour_names", [])
        day_indexes = {name: index for index, name in enumerate(day_names)}
        hour_indexes = {name: index for index, name in enumerate(hour_names)}

        blocked: List[ScheduledActivity] = []

        def add_blocked_activity(
            *,
            teacher_id: str = "",
            group_id: str = "",
            slot_label: str,
            constraint: str,
        ) -> None:
            text = str(slot_label).strip()
            day_label, separator, hour_label = text.rpartition(" ")
            if not separator:
                day_label, separator, hour_label = text.rpartition("-")
            if not separator:
                return

            day_key = next(
                (name for name in day_indexes if name.casefold() == day_label.strip().casefold()),
                None,
            )
            hour_key = next(
                (name for name in hour_indexes if name.casefold() == hour_label.strip().casefold()),
                None,
            )
            if day_key is None or hour_key is None:
                return

            day_index = day_indexes[day_key]
            hour_index = hour_indexes[hour_key]
            teaching_block = TeachingBlock(
                id=f"blocked-{constraint}-{teacher_id or group_id}-{day_index}-{hour_index}",
                duration=0.5,
                order=0,
                duration_blocks=1,
                preferred_teacher_id=teacher_id or None,
                metadata={"synthetic": True, "constraint": constraint},
            )
            blocked.append(
                ScheduledActivity(
                    teaching_block=teaching_block,
                    day=day_index,
                    start_timeslot=TimeSlot(day=day_index, period=hour_index),
                    duration=1,
                    room_id="",
                    teacher_id=teacher_id,
                    group_id=group_id,
                    metadata={"synthetic": True, "constraint": constraint},
                )
            )

        for restriction in teacher_restrictions:
            teacher = (restriction.get("teacher") or "").strip()
            if not teacher:
                continue
            for slot in restriction.get("unavailable_slots") or []:
                add_blocked_activity(teacher_id=teacher, slot_label=str(slot), constraint="teacher_not_available")
            for slot_label in self._expand_preferred_availability_to_blocked_slots(
                restriction.get("preferred_availability") or [], day_names, hour_names
            ):
                add_blocked_activity(teacher_id=teacher, slot_label=slot_label, constraint="teacher_not_available")

        for restriction in group_restrictions:
            group = (restriction.get("group") or "").strip()
            if not group:
                continue
            for slot in restriction.get("unavailable_slots") or []:
                add_blocked_activity(group_id=group, slot_label=str(slot), constraint="group_not_available")
            for slot_label in self._expand_preferred_availability_to_blocked_slots(
                restriction.get("preferred_availability") or [], day_names, hour_names
            ):
                add_blocked_activity(group_id=group, slot_label=slot_label, constraint="group_not_available")
            # Un descans desat és una franja ocupada del grup: ni el generador, ni
            # la compactació ni els moviments manuals hi poden posar una classe.
            for slot in restriction.get("break_slots") or []:
                add_blocked_activity(group_id=group, slot_label=str(slot), constraint="group_break")

        return blocked

    @staticmethod
    def _resolve_consecutive_pairs(assignments: List[Dict[str, Any]]) -> List[tuple]:
        """Parelles (assignació, parella) definides per `consecutive_group`.
        Si no s'indica professor i hi ha diverses assignatures amb aquest
        nom al grup, es tria la darrera de la llista."""
        by_group_subject: Dict[tuple, List[Dict[str, Any]]] = {}
        for assignment in assignments:
            key = (
                str(assignment.get("group") or "").strip(),
                str(assignment.get("subject") or "").strip(),
            )
            by_group_subject.setdefault(key, []).append(assignment)

        pairs: List[tuple] = []
        seen_pairs: set = set()
        # Regla curricular específica: FOL UF3 de GP i dels grups COM ha de
        # quedar enganxada a una sessió GPP del mateix grup, independentment
        # del professor.
        for assignment in assignments:
            group = str(assignment.get("group") or "").strip()
            subject = str(assignment.get("subject") or "").strip()
            group_key = group.casefold()
            if not (group_key == "gp" or "com" in group_key) or subject.casefold() != "fol uf3":
                continue
            partners = by_group_subject.get((group, "GPP"), [])
            if not partners:
                continue
            partner = partners[-1]
            pair_id = frozenset({id(assignment), id(partner)})
            if pair_id in seen_pairs:
                continue
            seen_pairs.add(pair_id)
            pairs.append((assignment, partner))

        for assignment in assignments:
            partner_reference = (assignment.get("consecutive_group") or "").strip()
            if not partner_reference:
                continue
            partner_subject, separator, partner_teacher = partner_reference.partition("::")
            partner_subject = partner_subject.strip()
            partner_teacher = partner_teacher.strip() if separator else ""
            group = str(assignment.get("group") or "").strip()
            partners = by_group_subject.get((group, partner_subject), [])
            if partner_teacher:
                expected_teachers = {name.casefold() for name in teacher_names(partner_teacher)}
                partner = next(
                    (
                        candidate
                        for candidate in partners
                        if {name.casefold() for name in teacher_names(candidate.get("teacher"))} == expected_teachers
                    ),
                    None,
                )
            else:
                partner = partners[-1] if partners else None
            if partner is None or partner is assignment:
                continue
            pair_id = frozenset({id(assignment), id(partner)})
            if pair_id in seen_pairs:
                continue
            seen_pairs.add(pair_id)
            pairs.append((assignment, partner))

        return pairs

    def _apply_consecutive_group_preferences(
        self, proposal: ScheduleProposal, assignments: List[Dict[str, Any]], hour_names: List[str]
    ) -> ScheduleProposal:
        """Si una assignació té `consecutive_group` apuntant al nom d'una
        altra assignatura del mateix grup, intenta col·locar-les una justa
        darrere l'altra (mateix dia, sense forat). Preferència: si una
        acaba en '1Q' i l'altra en '2Q', la 1Q va primera, però s'accepta
        l'ordre invers si és l'única manera de fer-les consecutives."""
        hour_index = {name: index for index, name in enumerate(hour_names)}

        pairs = self._resolve_consecutive_pairs(assignments)

        if not pairs:
            return proposal

        activities = list(proposal.activities)
        by_key = {(a.subject, a.group, a.teacher): a for a in activities}

        def quarter(activity) -> str | None:
            text = (activity.subject or "").strip().lower()
            if text.endswith("1q"):
                return "1q"
            if text.endswith("2q"):
                return "2q"
            return None

        def is_adjacent(first, second) -> bool:
            if first.start not in hour_index or second.start not in hour_index:
                return False
            return (
                first.day == second.day
                and hour_index[second.start] == hour_index[first.start] + (first.duration or 1)
            )

        for assignment_a, assignment_b in pairs:
            key_a = (assignment_a["subject"], assignment_a["group"], assignment_a["teacher"])
            key_b = (assignment_b["subject"], assignment_b["group"], assignment_b["teacher"])
            act_a = by_key.get(key_a)
            act_b = by_key.get(key_b)
            if act_a is None or act_b is None or act_a is act_b:
                continue
            if act_a.start not in hour_index or act_b.start not in hour_index:
                continue
            if is_adjacent(act_a, act_b) or is_adjacent(act_b, act_a):
                continue

            quarter_a, quarter_b = quarter(act_a), quarter(act_b)
            if quarter_a == "2q" and quarter_b == "1q":
                preferred_first, preferred_second = act_b, act_a
            else:
                preferred_first, preferred_second = act_a, act_b

            baseline_schedule = self._build_schedule(activities)
            baseline_conflicts = self._scheduler_engine.validate(baseline_schedule)
            baseline_keys = {self._conflict_key(conflict) for conflict in baseline_conflicts}

            for first, second in ((preferred_first, preferred_second), (preferred_second, preferred_first)):
                if second.fixed:
                    continue
                start_index = hour_index.get(first.start)
                if start_index is None:
                    continue
                new_index = start_index + (first.duration or 1)
                # La classe consecutiva ha d'acabar dins la jornada (les
                # classes acaben com a màxim a les 21:30).
                if new_index + (second.duration or 1) > self._school_calendar.periods_per_day:
                    continue

                original_day, original_start = second.day, second.start
                second.day = first.day
                second.start = hour_names[new_index]

                candidate_schedule = self._build_schedule(activities)
                candidate_conflicts = self._scheduler_engine.validate(candidate_schedule)
                new_keys = [
                    conflict for conflict in candidate_conflicts
                    if self._conflict_key(conflict) not in baseline_keys
                ]
                if not new_keys:
                    break

                second.day, second.start = original_day, original_start

        final_schedule = self._build_schedule(activities)
        final_conflicts = self._scheduler_engine.validate(final_schedule)

        return ScheduleProposal(
            id=proposal.id,
            activities=activities,
            score=proposal.score,
            conflicts=final_conflicts,
            warnings=proposal.warnings,
            score_breakdown=getattr(proposal, "score_breakdown", None),
            metadata=dict(proposal.metadata or {}),
        )

    def _match_quarter_pairs(
        self, ones: List[Activity], twos: List[Activity]
    ) -> List[Tuple[Activity, Activity]]:
        """Aparella cada activitat marcada 1Q amb una de 2Q del mateix grup
        pare (mai 1Q amb 1Q ni 2Q amb 2Q). Quan un grup té més d'una parella
        possible, prioritza les combinacions on coincideix el professor;
        la resta s'aparellen en l'ordre en què apareixen com a darrer recurs,
        perquè cap activitat 1Q o 2Q es quedi sense parella si n'hi ha una
        de disponible. L'ordre retornat és sempre (activitat_1Q, activitat_2Q)."""
        remaining_ones = list(ones)
        remaining_twos = list(twos)
        pairs: List[Tuple[Activity, Activity]] = []

        for one in list(remaining_ones):
            match = next(
                (two for two in remaining_twos if (one.teacher or "").strip() and one.teacher == two.teacher),
                None,
            )
            if match is not None:
                pairs.append((one, match))
                remaining_ones.remove(one)
                remaining_twos.remove(match)

        # Mateix criteri que el solver (`quarter_pair_indexes`): sense professor
        # en comú, la 2Q d'igual durada primer; si no, la primera que quedi.
        for one in remaining_ones:
            if not remaining_twos:
                break
            two = min(
                enumerate(remaining_twos),
                key=lambda item: ((item[1].duration or 0) != (one.duration or 0), item[0]),
            )[1]
            remaining_twos.remove(two)
            pairs.append((one, two))

        return pairs

    # Activitats que no són classes del grup i no es poden moure a un altre dia.
    _NON_SPREADABLE_SUBJECTS = {"descans", "tutoria", "coordinació", "hores de centre", "reunió de claustre"}

    def _reduce_teacher_gaps(self, activities: List[Activity], assignments: List[Dict[str, Any]]) -> int:
        """Redueix els forats interns de l'horari dels professors (classes que
        queden soltes, p. ex. una a les 15:00 i l'altra a les 20:00).

        Regla: com a molt una franja lliure al dia, o fins a tres si cauen al
        migdia (dinar). Es prova de moure una classe d'un sol professor i un sol
        grup enganxant-la a una altra activitat del mateix professor un dia en
        què ja ve (mai s'afegeixen dies d'assistència). Cada moviment només es
        queda si baixa el cost de forats, no augmenta els forats del grup i no
        crea cap conflicte nou al validador. No es toquen classes fixes, 1Q/2Q,
        grups combinats, hores especials ni les lligades per "Consecutiva amb".
        Retorna el nombre de moviments fets."""
        hour_names = self._time_labels.get("hour_names", [])
        hour_index = {name: position for position, name in enumerate(hour_names)}
        if not hour_index:
            return 0
        last_period = len(hour_names) - 1  # l'última etiqueta només marca el final
        midday_from = hour_index.get("12:00", 8)
        midday_to = hour_index.get("15:00", 14)

        protected = set()
        for first, second in self._resolve_consecutive_pairs(assignments):
            for item in (first, second):
                protected.add((
                    str(item.get("subject") or "").strip().casefold(),
                    str(item.get("group") or "").strip().casefold(),
                    str(item.get("teacher") or "").strip().casefold(),
                ))

        def teacher_day_cost(teacher: str, day: str) -> int:
            occupied = set()
            for item in activities:
                if item.day != day or item.start not in hour_index:
                    continue
                if teacher in {name.strip().casefold() for name in teacher_names(item.teacher)}:
                    first = hour_index[item.start]
                    occupied.update(range(first, first + max(int(item.duration or 1), 1)))
            if len(occupied) < 2:
                return 0
            cost, run = 0, 0
            for period in range(min(occupied), max(occupied) + 2):
                if period <= max(occupied) and period not in occupied:
                    run += 1
                    continue
                if run:
                    start = period - run
                    midday = start >= midday_from and period <= midday_to
                    cost += max(0, run - (3 if midday else 1))
                    run = 0
            return cost

        def teacher_total(teacher: str) -> int:
            return sum(teacher_day_cost(teacher, day) for day in {item.day for item in activities})

        def group_first_start(group: str, day: str) -> Optional[int]:
            starts = [
                hour_index[other.start]
                for other in activities
                if other.day == day and other.start in hour_index and group in group_names(other.group)
            ]
            return min(starts) if starts else None

        def movable(item: Activity) -> bool:
            return (
                not item.fixed
                and len(teacher_names(item.teacher)) == 1
                and len(group_names(item.group)) == 1
                and (item.subject or "").strip().casefold() not in self._NON_SPREADABLE_SUBJECTS
                and not is_non_class_subject(item.subject)
                and quarter_suffix(item.subject) is None
                and quarter_suffix(item.group) is None
                and (
                    str(item.subject).strip().casefold(),
                    str(item.group).strip().casefold(),
                    str(item.teacher).strip().casefold(),
                ) not in protected
                and item.start in hour_index
            )

        baseline_keys = {
            self._conflict_key(conflict)
            for conflict in self._scheduler_engine.validate(self._build_schedule(list(activities)))
        }
        moves_done = 0
        validations_left = 600
        for _round in range(3):
            progressed = False
            offenders = []
            for item in activities:
                if not movable(item):
                    continue
                teacher = str(item.teacher).strip().casefold()
                if teacher_day_cost(teacher, item.day) > 0:
                    offenders.append(item)
            for item in offenders:
                teacher = str(item.teacher).strip().casefold()
                group = group_names(item.group)[0]
                duration = max(int(item.duration or 1), 1)
                source = (item.day, item.start)
                my_days = {
                    other.day for other in activities
                    if other is not item and teacher in {n.strip().casefold() for n in teacher_names(other.teacher)}
                }
                candidates = []
                for day in my_days | {source[0]}:
                    for begin in range(0, last_period - duration + 1):
                        if (day, hour_names[begin]) != source:
                            candidates.append((day, hour_names[begin]))
                if not candidates:
                    continue
                days_touched = {source[0]} | {day for day, _ in candidates}
                names = {group}
                cost_before = {day: teacher_day_cost(teacher, day) for day in days_touched}
                gaps_before = {day: self._group_gap_slots(activities, names, {day}) for day in days_touched}
                firsts_before = {day: group_first_start(group, day) for day in days_touched}
                scored = []
                for day, start in dict.fromkeys(candidates):
                    item.day, item.start = day, start
                    after_cost = teacher_day_cost(teacher, source[0]) + (
                        teacher_day_cost(teacher, day) if day != source[0] else 0
                    )
                    item.day, item.start = source
                    before_cost = cost_before[source[0]] + (cost_before[day] if day != source[0] else 0)
                    if after_cost < before_cost:
                        scored.append((after_cost - before_cost, day, start))
                def repeats_subject(day: str) -> bool:
                    return any(
                        other is not item and other.day == day
                        and str(other.subject).strip().casefold() == str(item.subject).strip().casefold()
                        and str(other.group).strip().casefold() == str(item.group).strip().casefold()
                        for other in activities
                    )

                scored = [entry for entry in scored if entry[1] == source[0] or not repeats_subject(entry[1])]
                for _delta, day, start in sorted(scored):
                    if validations_left <= 0:
                        return moves_done
                    item.day, item.start = day, start
                    group_ok = all(
                        self._group_gap_slots(activities, names, {d}) <= gaps_before[d]
                        for d in {source[0], day}
                    ) and all(
                        firsts_before[d] is None
                        or (group_first_start(group, d) is not None and group_first_start(group, d) <= firsts_before[d])
                        for d in {source[0], day}
                        if d != source[0] or firsts_before[d] is not None
                    ) and firsts_before[day] is not None
                    if group_ok:
                        validations_left -= 1
                        conflicts = self._scheduler_engine.validate(self._build_schedule(list(activities)))
                        if not any(self._conflict_key(c) not in baseline_keys for c in conflicts):
                            moves_done += 1
                            progressed = True
                            break
                    item.day, item.start = source
            if not progressed:
                break
        # Segon pas: una classe que acaba a l'última franja del dia del seu grup
        # mentre abans de la primera classe hi ha lloc lliure, s'avança al
        # principi del dia del grup (p. ex. un GPP a les 20:00 quan a les 15:00
        # hi ha forat). No pot empitjorar els forats del professor ni del grup.
        for item in list(activities):
            if not movable(item) or validations_left <= 0:
                continue
            duration = max(int(item.duration or 1), 1)
            if hour_index[item.start] + duration != last_period:
                continue
            teacher = str(item.teacher).strip().casefold()
            group = group_names(item.group)[0]
            others = [
                other for other in activities
                if other is not item and other.day == item.day and other.start in hour_index
                and group in group_names(other.group)
            ]
            if not others:
                continue
            target = min(hour_index[other.start] for other in others) - duration
            if target < 0 or hour_names[target] == item.start:
                continue
            source = (item.day, item.start)
            cost_before = teacher_day_cost(teacher, item.day)
            gaps_before = self._group_gap_slots(activities, {group}, {item.day})
            item.start = hour_names[target]
            validations_left -= 1
            conflicts = self._scheduler_engine.validate(self._build_schedule(list(activities)))
            if (
                teacher_day_cost(teacher, item.day) <= cost_before
                and self._group_gap_slots(activities, {group}, {item.day}) <= gaps_before
                and not any(self._conflict_key(c) not in baseline_keys for c in conflicts)
            ):
                moves_done += 1
            else:
                item.day, item.start = source
        return moves_done

    def _spread_group_days(self, activities: List[Activity], assignments: List[Dict[str, Any]]) -> None:
        """Les assignatures de cada grup han de quedar repartides entre tots els
        dies lectius. Si un grup té un dia sense cap classe, s'hi mou una classe
        d'un dia carregat, sempre que el validador no detecti cap conflicte nou
        (disponibilitat, màxims de dies, horari del grup...) i que no es creï
        cap forat de més d'una franja. No es toquen les classes fixes, les de
        grups combinats, les 1Q/2Q, ni les lligades per "Consecutiva amb"."""
        day_names = self._time_labels.get("day_names", [])
        hour_names = self._time_labels.get("hour_names", [])
        hour_index = {name: position for position, name in enumerate(hour_names)}
        if not day_names or not hour_index:
            return
        last_period = len(hour_names) - 1  # l'última etiqueta només marca el final

        protected = set()
        for first, second in self._resolve_consecutive_pairs(assignments):
            for item in (first, second):
                protected.add(
                    (
                        str(item.get("subject") or "").strip().casefold(),
                        str(item.get("group") or "").strip().casefold(),
                        str(item.get("teacher") or "").strip().casefold(),
                    )
                )

        def interior_gap(group: str, day: str) -> int:
            spans = sorted(
                (hour_index[item.start], hour_index[item.start] + item.duration)
                for item in activities
                if item.day == day and group in group_names(item.group) and item.start in hour_index
            )
            gap, end = 0, None
            for start, finish in spans:
                if end is not None and start > end:
                    gap = max(gap, start - end)
                end = finish if end is None else max(end, finish)
            return gap

        def new_conflicts(baseline: set) -> bool:
            conflicts = self._scheduler_engine.validate(self._build_schedule(list(activities)))
            return any(self._conflict_key(conflict) not in baseline for conflict in conflicts)

        baseline_keys = {
            self._conflict_key(conflict)
            for conflict in self._scheduler_engine.validate(self._build_schedule(list(activities)))
        }
        def movable(item: Activity, group: str, mine: List[Activity]) -> bool:
            return (
                set(group_names(item.group)) == {group}
                and not item.fixed
                and (item.subject or "").strip().casefold() not in self._NON_SPREADABLE_SUBJECTS
                and quarter_suffix(item.subject) is None
                and quarter_suffix(item.group) is None
                and (item.subject.strip().casefold(), item.group.strip().casefold(), str(item.teacher).strip().casefold())
                not in protected
                and sum(1 for other in mine if other.day == item.day and other is not item) >= 1
            )

        def try_move(item: Activity, group: str, target_days: List[str], reference_start: int) -> bool:
            source_day, source_start = item.day, item.start
            source_gap_before = interior_gap(group, source_day)
            periods = sorted(range(0, last_period - item.duration + 1), key=lambda value: abs(value - reference_start))
            for target_day in target_days:
                for period in periods:
                    item.day, item.start = target_day, hour_names[period]
                    if (
                        interior_gap(group, target_day) <= 1
                        and interior_gap(group, source_day) <= max(1, source_gap_before)
                        and not new_conflicts(baseline_keys)
                    ):
                        return True
            item.day, item.start = source_day, source_start
            return False

        all_groups = sorted({name for item in activities for name in group_names(item.group)})
        for group in all_groups:
            # 1) Dies lectius sense cap classe: s'hi mou una classe d'un dia carregat.
            for _ in range(3):
                mine = [item for item in activities if group in group_names(item.group)]
                used_days = {item.day for item in mine}
                empty_days = [day for day in day_names if day not in used_days]
                if not mine or not empty_days or len(used_days) < 2:
                    break
                load: Dict[str, int] = {}
                for item in mine:
                    load[item.day] = load.get(item.day, 0) + item.duration
                reference_start = min((hour_index[item.start] for item in mine if item.start in hour_index), default=0)
                candidates = sorted(
                    (item for item in mine if movable(item, group, mine)),
                    key=lambda item: (-load[item.day], item.duration),
                )
                if not any(try_move(item, group, empty_days, reference_start) for item in candidates):
                    break

            # 2) Equilibri entre els dies amb classe: del dia més carregat al menys
            # carregat, només mentre la diferència millori (sense passar-se).
            for _ in range(6):
                mine = [item for item in activities if group in group_names(item.group)]
                load = {}
                for item in mine:
                    load[item.day] = load.get(item.day, 0) + item.duration
                if len(load) < 2:
                    break
                heavy = max(load, key=lambda day: load[day])
                light = min(load, key=lambda day: load[day])
                spread = load[heavy] - load[light]
                if spread <= 2:  # com a màxim 1 h de diferència
                    break
                reference_start = min((hour_index[item.start] for item in mine if item.start in hour_index), default=0)
                candidates = sorted(
                    (item for item in mine if item.day == heavy and item.duration < spread and movable(item, group, mine)),
                    key=lambda item: abs(item.duration - spread / 2),
                )
                if not any(try_move(item, group, [light], reference_start) for item in candidates):
                    break

    def _center_unequal_quarter_pairs(self, activities: List[Activity]) -> None:
        """Parelles 1Q/2Q que comparteixen dia i hora d'inici però duren
        diferent (p.ex. 4 h i 3 h): si la més curta queda alineada per dalt,
        en el seu quadrimestre deixa tot el sobrant (2 franges de 30 min)
        buit i seguit. Es fa començar una franja més tard, de manera que el
        sobrant es reparteix (una franja al principi i una al final) i cap
        buit no passa d'una franja. Només es mou si no crea cap conflicte."""
        hour_names = self._time_labels.get("hour_names", [])
        hour_index = {name: position for position, name in enumerate(hour_names)}
        if not hour_index:
            return

        by_parent: Dict[str, Dict[str, List[Activity]]] = {}
        for activity in activities:
            parent, quarter_marker = _parent_and_quarter(activity.group, activity.subject)
            if quarter_marker is None:
                continue
            for individual_name in group_names(parent) or (parent,):
                by_parent.setdefault(individual_name, {"1q": [], "2q": []})[quarter_marker].append(activity)

        pairs: List[Tuple[Activity, Activity]] = []
        seen: set = set()
        for buckets in by_parent.values():
            for pair in self._match_quarter_pairs(buckets["1q"], buckets["2q"]):
                key = frozenset({id(pair[0]), id(pair[1])})
                if key not in seen:
                    seen.add(key)
                    pairs.append(pair)

        baseline_keys = {
            self._conflict_key(conflict)
            for conflict in self._scheduler_engine.validate(self._build_schedule(list(activities)))
        }
        for first, second in pairs:
            if first.day != second.day or first.start != second.start:
                continue
            longer, shorter = (first, second) if first.duration >= second.duration else (second, first)
            offset = (longer.duration - shorter.duration) // 2
            position = hour_index.get(shorter.start)
            if offset < 1 or shorter.fixed or position is None or position + offset >= len(hour_names):
                continue
            # Si el grup té classes enganxades just darrere de la més curta,
            # es desplacen també (en cadena) la mateixa quantitat.
            moved: List[Tuple[Activity, str]] = [(shorter, shorter.start)]
            chain_ok = True
            queue = [(shorter, position + shorter.duration)]
            while queue and chain_ok:
                current, end_index = queue.pop()
                for other in activities:
                    if other in (first, second) or any(other is item for item, _ in moved):
                        continue
                    if other.day != current.day or hour_index.get(other.start) != end_index:
                        continue
                    if not set(group_names(other.group)) & set(group_names(current.group)):
                        continue
                    other_position = hour_index[other.start]
                    if other.fixed or other_position + offset + other.duration > len(hour_names) - 1:
                        chain_ok = False
                        break
                    moved.append((other, other.start))
                    queue.append((other, other_position + other.duration))
            if not chain_ok:
                continue
            for item, _ in moved:
                item.start = hour_names[hour_index[item.start] + offset]
            conflicts = self._scheduler_engine.validate(self._build_schedule(list(activities)))
            if any(self._conflict_key(conflict) not in baseline_keys for conflict in conflicts):
                for item, original_start in moved:
                    item.start = original_start

    def _apply_quarter_pair_alignment(self, proposal: ScheduleProposal) -> ScheduleProposal:
        """Si dues activitats són la variant 1Q i 2Q del mateix grup pare,
        intenta que comparteixin exactament la mateixa casella (dia i hora),
        perquè es mostrin juntes al calendari, sempre que això no introdueixi
        cap conflicte nou.

        Primer busca la franja MÉS D'HORA de tota la setmana on totes dues
        hi càpiguen (evita que la parella quedi relegada a l'hora on una
        d'elles va caure per casualitat durant la generació inicial, per
        exemple perquè altres assignatures del grup ja ocupaven la primera
        hora). Si no en troba cap (o si les dues duren coses diferents, cas
        en què compartir franja exacta no és possible), cau al comportament
        anterior: prova només les dues franges on ja es troben."""
        activities = list(proposal.activities)

        by_parent: Dict[str, Dict[str, List[Activity]]] = {}
        for activity in activities:
            parent, quarter_marker = _parent_and_quarter(activity.group, activity.subject)
            if quarter_marker is None:
                continue
            # Cada activitat compta per a CADA grup individual que hi
            # assisteix, no nomes pel text exacte del grup pare: una
            # activitat de 'GI, GP' ha de poder-se aparellar tant amb una
            # activitat nomes de GI com nomes de GP.
            for individual_name in group_names(parent) or (parent,):
                by_parent.setdefault(individual_name, {"1q": [], "2q": []})[quarter_marker].append(activity)

        pairs_to_align: List[Tuple[Activity, Activity]] = []
        seen_pairs: set = set()
        for buckets in by_parent.values():
            for pair in self._match_quarter_pairs(buckets["1q"], buckets["2q"]):
                pair_key = frozenset({id(pair[0]), id(pair[1])})
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                pairs_to_align.append(pair)

        if not pairs_to_align:
            return proposal

        baseline_schedule = self._build_schedule(activities)
        baseline_conflicts = self._scheduler_engine.validate(baseline_schedule)
        baseline_keys = {self._conflict_key(conflict) for conflict in baseline_conflicts}
        original_positions = {
            id(activity): (activity.day, activity.start)
            for activity in activities
        }

        for act_a, act_b in pairs_to_align:
            if act_a.day == act_b.day and act_a.start == act_b.start:
                continue  # ja comparteixen casella

            if (
                _parent_and_quarter(act_a.group, act_a.subject)[1] != "1q"
                or _parent_and_quarter(act_b.group, act_b.subject)[1] != "2q"
            ) and (
                _parent_and_quarter(act_a.group, act_a.subject)[1] != "2q"
                or _parent_and_quarter(act_b.group, act_b.subject)[1] != "1q"
            ):
                continue

            if act_a.fixed or act_b.fixed:
                fixed_activity = act_a if act_a.fixed else act_b
                flexible_activity = act_b if act_a.fixed else act_a
                if act_a.fixed and act_b.fixed:
                    continue

                original_day, original_start = flexible_activity.day, flexible_activity.start
                flexible_activity.day, flexible_activity.start = fixed_activity.day, fixed_activity.start
                candidate_schedule = self._build_schedule(activities)
                candidate_conflicts = self._scheduler_engine.validate(candidate_schedule)
                new_conflicts = [
                    conflict for conflict in candidate_conflicts
                    if self._conflict_key(conflict) not in baseline_keys
                ]
                if new_conflicts:
                    flexible_activity.day, flexible_activity.start = original_day, original_start
                continue

            aligned = False

            earliest = self._earliest_common_slot_for_pair(act_a, act_b, activities, baseline_keys)
            if earliest is not None:
                day, start = earliest
                act_a.day, act_a.start = day, start
                act_b.day, act_b.start = day, start
                aligned = True

            if not aligned:
                pair_start_indexes = [
                    self._time_labels.get("hour_names", []).index(start)
                    for start in (act_a.start, act_b.start)
                    if start in self._time_labels.get("hour_names", [])
                ]
                earliest_allowed_index = max(pair_start_indexes, default=0)
                pair_names = set(group_names(act_a.group)) | set(group_names(act_b.group))
                pair_days = {act_a.day, act_b.day}
                gaps_before = self._group_gap_slots(activities, pair_names, pair_days)
                # Primer s'alinea a la franja més tardana; només si això crea un
                # conflicte o un forat al grup es prova la franja de la que
                # comença abans.
                for takes_later_start in (True, False):
                    for first, second in ((act_a, act_b), (act_b, act_a)):
                        if second.fixed:
                            continue
                        if first.start not in self._time_labels.get("hour_names", []):
                            continue
                        first_is_later = self._time_labels["hour_names"].index(first.start) >= earliest_allowed_index
                        if first_is_later != takes_later_start:
                            continue
                        original_day, original_start = second.day, second.start
                        second.day, second.start = first.day, first.start

                        candidate_schedule = self._build_schedule(activities)
                        candidate_conflicts = self._scheduler_engine.validate(candidate_schedule)
                        new_keys = [
                            conflict for conflict in candidate_conflicts
                            if self._conflict_key(conflict) not in baseline_keys
                        ]
                        if not new_keys and self._group_gap_slots(activities, pair_names, pair_days) <= gaps_before:
                            aligned = True
                            break

                        second.day, second.start = original_day, original_start
                    if aligned:
                        break

        final_schedule = self._build_schedule(activities)
        final_conflicts = self._scheduler_engine.validate(final_schedule)
        final_new_conflicts = [
            conflict
            for conflict in final_conflicts
            if self._conflict_key(conflict) not in baseline_keys
        ]
        if final_new_conflicts:
            for activity in activities:
                activity.day, activity.start = original_positions[id(activity)]
            final_schedule = self._build_schedule(activities)
            final_conflicts = self._scheduler_engine.validate(final_schedule)

        return ScheduleProposal(
            id=proposal.id,
            activities=activities,
            score=proposal.score,
            conflicts=final_conflicts,
            warnings=proposal.warnings,
            score_breakdown=getattr(proposal, "score_breakdown", None),
            metadata=dict(proposal.metadata or {}),
        )

    def _earliest_common_slot_for_pair(
        self,
        act_a: Activity,
        act_b: Activity,
        activities: List[Activity],
        baseline_keys: set,
    ) -> Optional[Tuple[str, str]]:
        """Busca la primera casella comuna on la parella encaixa sense nous conflictes."""
        day_names = self._time_labels.get("day_names", [])
        hour_names = self._time_labels.get("hour_names", [])
        if not day_names or not hour_names:
            return None

        original_a = (act_a.day, act_a.start)
        original_b = (act_b.day, act_b.start)
        original_start_indexes = [
            hour_names.index(start)
            for _, start in (original_a, original_b)
            if start in hour_names
        ]
        earliest_allowed_index = max(original_start_indexes, default=0)
        required_slots = max(act_a.duration or 1, act_b.duration or 1)

        # Només es busca al dia (o als dos dies) on ja són: moure la parella al
        # primer dia possible de la setmana carregava sempre el dilluns.
        allowed_days = {original_a[0], original_b[0]}
        pair_names = set(group_names(act_a.group)) | set(group_names(act_b.group))
        pair_days = set(allowed_days)
        gaps_before = self._group_gap_slots(activities, pair_names, pair_days)
        for day_index in self._school_calendar.days:
            if day_index >= len(day_names) or day_names[day_index] not in allowed_days:
                continue
            for slot in self._school_calendar.periods_for_day(day_index):
                if slot.period < earliest_allowed_index:
                    continue
                if slot.period + required_slots > self._school_calendar.periods_per_day:
                    continue
                if slot.period >= len(hour_names):
                    continue

                day_label = day_names[day_index]
                start_label = hour_names[slot.period]

                if (day_label, start_label) == original_a and (day_label, start_label) == original_b:
                    continue

                act_a.day, act_a.start = day_label, start_label
                act_b.day, act_b.start = day_label, start_label

                candidate_schedule = self._build_schedule(activities)
                candidate_conflicts = self._scheduler_engine.validate(candidate_schedule)
                new_keys = [
                    conflict for conflict in candidate_conflicts
                    if self._conflict_key(conflict) not in baseline_keys
                ]
                if not new_keys and self._group_gap_slots(activities, pair_names, pair_days) <= gaps_before:
                    act_a.day, act_a.start = original_a
                    act_b.day, act_b.start = original_b
                    return day_label, start_label

                act_a.day, act_a.start = original_a
                act_b.day, act_b.start = original_b

        return None

    def _repair_shared_gi_gp_day_edges(
        self,
        activities: List[Activity],
        generator: SchedulerGenerator,
        context: GenerationContext,
    ) -> List[Activity]:
        day_names = context.configuration.get("day_names") or self._time_labels.get("day_names", [])
        hour_names = context.configuration.get("hour_names") or self._time_labels.get("hour_names", [])
        day_index = {name: index for index, name in enumerate(day_names)}
        hour_index = {name: index for index, name in enumerate(hour_names)}
        scheduled = []

        for index, activity in enumerate(activities):
            day = day_index.get(activity.day)
            start = hour_index.get(activity.start)
            if day is None or start is None:
                return activities

            duration = max(int(activity.duration or 1), 1)
            block = TeachingBlock(
                id=f"proposal-{activity.id}",
                duration=duration / 2,
                order=index,
                duration_blocks=duration,
                preferred_room_id=activity.room or None,
                preferred_teacher_id=activity.teacher or None,
                fixed=activity.fixed,
                fixed_day=activity.day if activity.fixed else None,
                fixed_start=activity.start if activity.fixed else None,
                metadata={
                    "proposal_index": index,
                    "subject": activity.subject,
                    "teacher": activity.teacher,
                    "group": activity.group,
                    "group_id": activity.group,
                    "room": activity.room,
                },
            )
            scheduled.append(ScheduledActivity(
                teaching_block=block,
                day=day,
                start_timeslot=TimeSlot(day=day, period=start),
                duration=duration,
                room_id=activity.room or None,
                teacher_id=activity.teacher or None,
                group_id=activity.group or None,
            ))

        synthetic = tuple(
            item
            for item in context.existing_scheduled_activities
            if (item.metadata or {}).get("synthetic")
            or (item.teaching_block.metadata or {}).get("synthetic")
        )
        edge_context = GenerationContext(
            school_calendar=context.school_calendar,
            existing_scheduled_activities=synthetic,
            blocked_time_slots=context.blocked_time_slots,
            configuration=context.configuration,
            random_seed=context.random_seed,
        )
        repaired = generator._arrange_shared_group_day_edges(scheduled, edge_context)
        by_index = {
            item.teaching_block.metadata["proposal_index"]: item
            for item in repaired
        }
        if len(by_index) != len(activities):
            return activities

        candidate = []
        changed = False
        for index, activity in enumerate(activities):
            item = by_index[index]
            if item.day >= len(day_names) or item.start_timeslot.period >= len(hour_names):
                return activities
            day = day_names[item.day]
            start = hour_names[item.start_timeslot.period]
            changed = changed or (day, start) != (activity.day, activity.start)
            candidate.append(Activity(
                id=activity.id,
                teacher=activity.teacher,
                subject=activity.subject,
                group=activity.group,
                room=activity.room,
                day=day,
                start=start,
                duration=activity.duration,
                fixed=activity.fixed,
            ))

        if not changed:
            return activities

        baseline_keys = {
            self._conflict_key(conflict)
            for conflict in self._scheduler_engine.validate(self._build_schedule(activities))
        }
        candidate_conflicts = self._scheduler_engine.validate(self._build_schedule(candidate))
        if any(self._conflict_key(conflict) not in baseline_keys for conflict in candidate_conflicts):
            return activities
        return candidate

    def _build_schedule(self, activities: List[Activity]) -> Schedule:
        schedule = Schedule()
        for activity in activities:
            schedule.add(activity)
        schedule.configuration = self._build_configuration()
        return schedule

    @contextmanager
    def _frozen_configuration(self):
        """Durant una generació les restriccions no canvien: la configuració de
        validació es calcula un sol cop (abans es recalculava milers de vegades,
        copiant les restriccions cada cop)."""
        self._frozen_depth = getattr(self, "_frozen_depth", 0) + 1
        try:
            yield
        finally:
            self._frozen_depth -= 1
            if self._frozen_depth == 0:
                self._frozen_config = None

    def _build_configuration(self) -> Dict[str, Any]:
        if getattr(self, "_frozen_depth", 0) > 0:
            if getattr(self, "_frozen_config", None) is None:
                self._frozen_config = self._compute_configuration()
            return dict(self._frozen_config)
        return self._compute_configuration()

    def _compute_configuration(self) -> Dict[str, Any]:
        group_restrictions = self._academic_data_repo.active_group_restrictions()
        hour_names = self._time_labels.get("hour_names", [])
        return {
            "day_names": self._time_labels.get("day_names", []),
            "hour_names": hour_names,
            "blocked_slots": self._collect_blocked_slots_cached(),
            "split_groups": {
                (group.get("name") or "").strip()
                for group in self._academic_data_repo.list_groups()
                if group.get("is_split")
            },
            "group_time_window_constraints": self._build_group_time_window_constraints(group_restrictions, hour_names),
            "group_max_days_constraints": self._build_group_max_days_constraints(group_restrictions),
            "group_min_daily_hours_constraints": self._build_group_min_daily_hours_constraints(group_restrictions),
            "teacher_max_days_constraints": self._build_teacher_max_days_constraints(
                self._academic_data_repo.active_teacher_restrictions()
            ),
            "teacher_max_span_constraints": self._build_teacher_max_span_constraints(
                self._academic_data_repo.active_teacher_restrictions()
            ),
            "teacher_split_shift": sorted(split_shift_teacher_names(self._academic_data_repo.list_teachers())),
            "teacher_max_span_strict": self._TEACHER_MAX_SPAN_STRICT,
            "teacher_hard_span_slots": int(self._TEACHER_HARD_SPAN_HOURS * 2),
            "teacher_max_long_days": self._TEACHER_MAX_LONG_DAYS,
            "teacher_max_attendance_days_constraints": self._build_teacher_max_days_constraints(
                self._academic_data_repo.active_teacher_restrictions(), key="max_attendance_days"
            ),
            # Parelles "Consecutiva amb": exceptuades de la regla "una assignatura
            # no es repeteix el mateix dia al grup".
            "consecutive_pairs": self._consecutive_pairs_configuration(),
            "support_pairs": self._support_pairs_configuration(),
            "same_day_split": self._same_day_split_configuration(
                self._academic_data_repo.active_canonical_assignments() if self._academic_data_repo else []
            ),
            # Descansos de grup (forats de 30 min): cap classe no els pot trepitjar.
            "group_break_slots": self._collect_group_break_slots(group_restrictions),
        }

    @staticmethod
    def _same_day_split_configuration(assignments: List[Dict[str, Any]]) -> List[tuple]:
        """(assignatura, grup, professor) de les assignacions que declaren 2 o
        més \"Durades de sessió permeses\": l'usuari les deixa partir i, per
        tant, repetir-se el mateix dia."""
        keys = []
        for assignment in assignments or []:
            lengths = [x for x in (assignment.get("allowed_session_lengths") or []) if x]
            if len(lengths) >= 2:
                keys.append((
                    str(assignment.get("subject") or "").strip(),
                    str(assignment.get("group") or "").strip(),
                    str(assignment.get("teacher") or "").strip(),
                ))
        return keys

    def _support_pairs_configuration(self) -> List[Dict[str, Any]]:
        """Associa una assignació de suport amb l'activitat principal.
        El camp intern `support_group` es guarda com
        `assignatura::grup::professor principal`.
        """
        if not self._academic_data_repo:
            return []
        pairs = []
        for support in self._academic_data_repo.active_canonical_assignments():
            reference = str(support.get("support_group") or "").strip()
            if not reference:
                continue
            parts = [part.strip() for part in reference.split("::")]
            if len(parts) != 3:
                continue
            main_subject, main_group, main_teacher = parts
            pairs.append({
                "main": (main_subject, main_group, main_teacher),
                "support": (
                    str(support.get("subject") or "").strip(),
                    str(support.get("group") or "").strip(),
                    str(support.get("teacher") or "").strip(),
                ),
            })
        return pairs

    def _consecutive_pairs_configuration(self) -> List[Dict[str, Any]]:
        if not self._academic_data_repo:
            return []
        assignments = self._academic_data_repo.active_canonical_assignments()
        return [
            {
                "a": (
                    str(first.get("subject") or "").strip(),
                    str(first.get("group") or "").strip(),
                    str(first.get("teacher") or "").strip(),
                ),
                "b": (
                    str(second.get("subject") or "").strip(),
                    str(second.get("group") or "").strip(),
                    str(second.get("teacher") or "").strip(),
                ),
            }
            for first, second in self._resolve_consecutive_pairs(assignments)
        ]

    def _collect_group_break_slots(self, group_restrictions: List[Dict[str, Any]]) -> Dict[str, set]:
        """{grup (minúscules): {(índex de dia, índex de franja), ...}} amb els
        descansos desats a les restriccions de grup (`break_slots`)."""
        day_index = {str(name).strip().casefold(): i for i, name in enumerate(self._time_labels.get("day_names", []))}
        hour_index = {str(name).strip().casefold(): i for i, name in enumerate(self._time_labels.get("hour_names", []))}
        result: Dict[str, set] = {}
        for restriction in group_restrictions:
            group = str(restriction.get("group") or "").strip().casefold()
            if not group:
                continue
            seen_days: set = set()
            for slot in restriction.get("break_slots") or []:
                day_label, _, hour_label = str(slot).strip().rpartition(" ")
                day = day_index.get(day_label.strip().casefold())
                hour = hour_index.get(hour_label.strip().casefold())
                if day is not None and day in seen_days:
                    continue
                if day is not None and hour is not None:
                    seen_days.add(day)
                    result.setdefault(group, set()).add((day, hour))
        return result

    def _load_snapshot(self) -> WorkingTimetableSnapshot:
        if self._working_timetable_repo is None:
            return WorkingTimetableSnapshot()
        return self._working_timetable_repo.load_snapshot()

    def _persist_proposal_state(
        self,
        proposal: ScheduleProposal,
        generation_stats: Dict[str, Any] | None,
        unscheduled_activities: List[Dict[str, Any]],
    ) -> None:
        if self._working_timetable_repo is None:
            return

        previous = self._load_snapshot()
        self._working_timetable_repo.save_snapshot(
            WorkingTimetableSnapshot(
                active_schedule=previous.active_schedule,
                current_proposal={
                    "id": proposal.id,
                    "activities": [serialize_activity(activity) for activity in proposal.activities],
                    "score": proposal.score,
                    "warnings": list(proposal.warnings),
                    "conflicts": [serialize_conflict(conflict) for conflict in proposal.conflicts],
                    "metadata": dict(proposal.metadata or {}),
                },
                generation_stats=generation_stats,
                unscheduled_activities=unscheduled_activities,
                metadata={**previous.metadata, "last_source": "proposal"},
            )
        )

    def _collect_blocked_slots_cached(self) -> Dict[tuple[str, str], set]:
        """Com `_collect_blocked_slots`, però només es recalcula quan canvien les
        restriccions (la validació es crida milers de vegades per proposta)."""
        if not self._academic_data_repo:
            return {}
        signature = hash(
            (
                tuple(
                    (str(item.get("teacher")), tuple(item.get("unavailable_slots") or ()))
                    for item in self._academic_data_repo.active_teacher_restrictions()
                ),
                tuple(
                    (
                        str(item.get("group")),
                        tuple(item.get("unavailable_slots") or ()),
                        tuple(item.get("break_slots") or ()),
                    )
                    for item in self._academic_data_repo.active_group_restrictions()
                ),
            )
        )
        cached = getattr(self, "_blocked_slots_cache", None)
        if cached is not None and cached[0] == signature:
            return cached[1]
        blocked = self._collect_blocked_slots()
        self._blocked_slots_cache = (signature, blocked)
        return blocked

    def _collect_blocked_slots(self) -> Dict[tuple[str, str], set]:
        """Retorna un mapa {(\"teacher\"|\"group\", nom): {(day_index, hour_index), ...}}
        combinant restriccions de l'Excel acadèmic."""
        teacher_restrictions = (
            self._academic_data_repo.active_teacher_restrictions() if self._academic_data_repo else []
        )
        group_restrictions = (
            self._academic_data_repo.active_group_restrictions() if self._academic_data_repo else []
        )
        blocked_activities = self._build_blocked_activities_from_restrictions(
            teacher_restrictions, group_restrictions
        )

        blocked: Dict[tuple[str, str], set] = {}
        for blocked_activity in blocked_activities:
            if blocked_activity.teacher_id:
                key = ("teacher", blocked_activity.teacher_id)
            elif blocked_activity.group_id:
                key = ("group", blocked_activity.group_id)
            else:
                continue
            blocked.setdefault(key, set()).add(
                (blocked_activity.day, blocked_activity.start_timeslot.period)
            )
        return blocked

    def _group_gap_slots(self, activities: List[Activity], names: set, days: set) -> int:
        """Franges buides entre classes (suma) dels grups indicats en aquells dies."""
        hour_index = {name: position for position, name in enumerate(self._time_labels.get("hour_names", []))}
        total = 0
        for name in names:
            for day in days:
                spans = sorted(
                    (hour_index[item.start], hour_index[item.start] + max(item.duration or 1, 1))
                    for item in activities
                    if item.day == day and name in group_names(item.group) and item.start in hour_index
                )
                end = None
                for begin, finish in spans:
                    if end is not None and begin > end:
                        total += begin - end
                    end = finish if end is None else max(end, finish)
        return total

    def _compact_without_conflicts(self, activities: List[Activity], baseline_keys: set) -> List[Activity]:
        """Compacta els grups (elimina forats entre classes) però validant cada
        moviment pel seu compte. `_compact_activities` empaqueta el grup sense
        mirar la disponibilitat dels professors ni les aules, així que pot crear
        conflictes; abans això feia descartar tota la compactació de la proposta
        i els forats es quedaven. Ara només es queda cada moviment que no crea
        cap conflicte nou respecte de la proposta original."""
        hour_names = self._time_labels.get("hour_names", [])
        hour_index = {name: position for position, name in enumerate(hour_names)}
        day_index = {name: position for position, name in enumerate(self._time_labels.get("day_names", []))}
        original = {id(activity): (activity.day, activity.start) for activity in activities}

        self._compact_activities(activities)  # modifica les hores in situ

        moves = [
            (activity, activity.day, activity.start)
            for activity in activities
            if (activity.day, activity.start) != original[id(activity)]
        ]
        for activity, _day, _start in moves:
            activity.day, activity.start = original[id(activity)]
        moves.sort(key=lambda move: (day_index.get(move[1], 0), hour_index.get(move[2], 0)))

        for activity, day, start in moves:
            previous = (activity.day, activity.start)
            names = set(group_names(activity.group))
            days = {previous[0], day}
            gaps_before = self._group_gap_slots(activities, names, days)
            activity.day, activity.start = day, start
            conflicts = self._scheduler_engine.validate(self._build_schedule(list(activities)))
            if self._group_gap_slots(activities, names, days) > gaps_before or any(
                self._conflict_key(conflict) not in baseline_keys for conflict in conflicts
            ):
                activity.day, activity.start = previous
        return activities

    def _compact_activities(self, activities: List[Activity]) -> tuple[List[Activity], List[int]]:
        """Reubica les activitats de cada grup, dia a dia, el més aviat
        possible dins la jornada per eliminar franges buides entre classes,
        respectant les franges no disponibles de grups i professors."""
        day_names = self._time_labels.get("day_names", [])
        hour_names = self._time_labels.get("hour_names", [])
        day_index = {name: index for index, name in enumerate(day_names)}
        hour_index = {name: index for index, name in enumerate(hour_names)}

        blocked_slots = self._collect_blocked_slots()
        normalized_group_blocked: Dict[str, set] = {}
        for (kind, name), slots in blocked_slots.items():
            if kind != "group":
                continue
            normalized_group_blocked.setdefault(normalize_group_name(name), set()).update(slots)

        group_restrictions = (
            self._academic_data_repo.active_group_restrictions() if self._academic_data_repo else []
        )
        group_time_windows = self._build_group_time_window_constraints(group_restrictions, hour_names)

        def first_valid_slot_index_after(minutes: int) -> int:
            for idx, slot in enumerate(hour_names):
                slot_minutes = self._parse_time_to_minutes(slot, hour_names)
                if slot_minutes is not None and slot_minutes >= minutes:
                    return idx
            return len(hour_names)

        def last_valid_slot_index_before(minutes: int) -> int:
            for idx in range(len(hour_names) - 1, -1, -1):
                slot_minutes = self._parse_time_to_minutes(hour_names[idx], hour_names)
                if slot_minutes is not None and slot_minutes <= minutes:
                    return idx
            return -1

        by_group_day: Dict[tuple[str, str], List[Activity]] = {}
        untouched: List[Activity] = []

        for activity in activities:
            if activity.group and activity.day in day_index and activity.start in hour_index:
                by_group_day.setdefault((activity.group, activity.day), []).append(activity)
            else:
                untouched.append(activity)

        compact_groups_by_day: Dict[tuple[str, str], List[Activity]] = {}
        compact_group_names_by_day: Dict[str, List[set[str]]] = {}
        for day in {activity_day for _, activity_day in by_group_day}:
            entries = [
                (group, group_activities)
                for (group, entry_day), group_activities in by_group_day.items()
                if entry_day == day
            ]
            parents = list(range(len(entries)))

            def find(index: int) -> int:
                while parents[index] != index:
                    parents[index] = parents[parents[index]]
                    index = parents[index]
                return index

            def union(first: int, second: int) -> None:
                first_root, second_root = find(first), find(second)
                if first_root != second_root:
                    parents[second_root] = first_root

            entry_names = [
                set(group_names(group) or (normalize_group_name(group),))
                for group, _ in entries
            ]
            for first in range(len(entries)):
                for second in range(first + 1, len(entries)):
                    if entry_names[first] & entry_names[second]:
                        union(first, second)

            components: Dict[int, set[str]] = {}
            component_activities: Dict[int, List[Activity]] = {}
            for index, ((_group, _activities), names) in enumerate(zip(entries, entry_names)):
                root = find(index)
                components.setdefault(root, set()).update(names)
                component_activities.setdefault(root, []).extend(_activities)

            compact_group_names_by_day[day] = []
            for component_index, root in enumerate(sorted(components)):
                compact_group_names_by_day[day].append(components[root])
                compact_groups_by_day[(f"{day}:{component_index}", day)] = component_activities[root]

        by_group_day = compact_groups_by_day

        moved_ids: List[int] = []
        result: List[Activity] = list(untouched)

        for (group, day), group_activities in by_group_day.items():
            day_idx = day_index[day]
            component_index = int(group.rsplit(":", 1)[1])
            individual_names = compact_group_names_by_day[day][component_index]
            group_blocked: set = set()
            for name in individual_names:
                group_blocked |= normalized_group_blocked.get(name, set())

            group_window_start_idx = 0
            group_window_end_idx = len(hour_names) - 1
            for name in individual_names:
                entry = group_time_windows.get((name or "").upper())
                if not entry:
                    continue
                window = entry.get("by_day", {}).get(day) or entry.get("default")
                if not window:
                    continue
                start_minutes, end_minutes = window
                group_window_start_idx = max(
                    group_window_start_idx,
                    first_valid_slot_index_after(start_minutes)
                    if start_minutes is not None else group_window_start_idx,
                )
                if end_minutes is not None:
                    group_window_end_idx = min(
                        group_window_end_idx,
                        last_valid_slot_index_before(end_minutes),
                    )

            ordered = sorted(group_activities, key=lambda activity: hour_index[activity.start])
            if len(ordered) == 1 and not group_window_start_idx and len(individual_names) > 1:
                result.extend(ordered)
                continue

            fixed_intervals = [
                (hour_index[activity.start], hour_index[activity.start] + max(activity.duration or 1, 1))
                for activity in ordered
                if activity.fixed
            ]
            cursor = group_window_start_idx
            for current in ordered:
                duration = max(current.duration or 1, 1)
                if current.fixed:
                    cursor = max(cursor, hour_index[current.start] + duration)
                    continue

                candidate = max(cursor, group_window_start_idx)
                while candidate < len(hour_names):
                    if candidate > group_window_end_idx:
                        break
                    if (day_idx, candidate) in group_blocked:
                        candidate += 1
                        continue
                    if candidate + duration > len(hour_names):
                        break
                    fixed_overlap_end = next(
                        (
                            fixed_end
                            for fixed_start, fixed_end in fixed_intervals
                            if candidate < fixed_end and candidate + duration > fixed_start
                        ),
                        None,
                    )
                    if fixed_overlap_end is not None:
                        candidate = fixed_overlap_end
                        continue
                    break

                if candidate > group_window_end_idx:
                    continue

                if candidate != hour_index[current.start]:
                    current.start = hour_names[candidate]
                    moved_ids.append(current.id)

                cursor = candidate + duration

            result.extend(sorted(ordered, key=lambda activity: hour_index[activity.start]))

        return result, moved_ids

    _MORNING_BREAK_GROUPS = {"1r apgi", "2n apgi", "pfi", "1r com", "2n com"}
    _AFTERNOON_BREAK_GROUPS = {"comú", "gp", "gi"}
    # Tots els grups de matí (grau mitjà, APGI i PFI) han de tenir pati si el dia
    # té més de 3 h seguides de classe al matí.
    _AUTO_BREAK_GROUPS = _MORNING_BREAK_GROUPS
    _AUTO_BREAK_MIN_RUN_SLOTS = 7  # més de 3 h = més de 6 franges de 30 min

    def _chain_shift_is_safe(
        self,
        activities: List[Activity],
        to_shift: List[Activity],
        hour_names: List[str],
        hour_index: Dict[str, int],
    ) -> bool:
        """Desplaçar 30 min més tard `to_shift` no xoca amb cap professor, aula ni
        franja no disponible d'un professor (només cal mirar la franja nova que ocupa
        cada classe, la de just després de l'última)."""
        shifted = {id(activity) for activity in to_shift}
        unavailable: Dict[str, set] = {}
        if self._academic_data_repo is not None:
            for record in self._academic_data_repo.active_teacher_restrictions():
                name = str(record.get("teacher") or "").strip().casefold()
                unavailable[name] = {str(slot).replace("-", " ").strip() for slot in record.get("unavailable_slots") or []}

        def teachers_of(activity: Activity) -> set:
            return {name.strip().casefold() for name in str(activity.teacher or "").split(",") if name.strip()}

        for activity in to_shift:
            new_slot = hour_index[activity.start] + max(activity.duration or 1, 1)
            if new_slot >= len(hour_names):
                return False
            teachers = teachers_of(activity)
            label = f"{activity.day} {hour_names[new_slot]}"
            if any(label in unavailable.get(name, set()) for name in teachers):
                return False
            for other in activities:
                if id(other) in shifted or other.day != activity.day or other.start not in hour_index:
                    continue
                first = hour_index[other.start]
                if not first <= new_slot < first + max(other.duration or 1, 1):
                    continue
                if teachers & teachers_of(other) or (activity.room and activity.room == other.room):
                    return False
        return True

    @staticmethod
    def _teacher_overlap_after_shift(activities: List[Activity], shifted: List[Activity], hour_index: Dict[str, int]) -> bool:
        """True si alguna classe desplaçada coincideix (en qualsevol franja que
        ocupi) amb una altra activitat del mateix professor aquell dia."""
        moved = {id(activity) for activity in shifted}

        def teachers(activity: Activity) -> set:
            return {name.strip().casefold() for name in str(activity.teacher or "").split(",") if name.strip()}

        def span(activity: Activity) -> range:
            first = hour_index.get(activity.start, -1)
            return range(first, first + max(int(activity.duration or 1), 1))

        for activity in shifted:
            mine, mine_teachers = set(span(activity)), teachers(activity)
            for other in activities:
                if other is activity or other.day != activity.day or not (teachers(other) & mine_teachers):
                    continue
                if mine & set(span(other)):
                    return True
        return False

    def _insert_default_group_breaks(
        self, activities: List[Activity], breaks_out: Optional[List[tuple]] = None
    ) -> List[Activity]:
        """Obre un buit de 30 min (descans flexible) en dies marcats a la
        restricció del grup (`break_days`), desplaçant les classes
        posteriors quan cal. No crea activitats `Descans`."""
        day_names = self._time_labels.get("day_names", [])
        hour_names = self._time_labels.get("hour_names", [])
        day_index = {name: index for index, name in enumerate(day_names)}
        hour_index = {name: index for index, name in enumerate(hour_names)}
        midday_idx = hour_index.get("14:00")

        by_group_day: Dict[tuple[str, str], List[Activity]] = {}
        for activity in activities:
            if activity.group and activity.day in day_index and activity.start in hour_index:
                by_group_day.setdefault((activity.group, activity.day), []).append(activity)

        # Cada pati es valida pel seu compte: si desplaçar les classes crea un
        # conflicte nou, només es desfà aquell dia (no tots els canvis).
        engine = getattr(self, "_scheduler_engine", None)

        def validated_keys() -> set:
            if engine is None:
                return set()
            return {self._conflict_key(c) for c in engine.validate(self._build_schedule(list(activities)))}

        baseline_keys = validated_keys()

        exception_slots_by_group: Dict[str, set] = {}
        break_days_by_group: Dict[str, set] = {}
        if self._academic_data_repo is not None:
            for restriction in self._academic_data_repo.list_group_restrictions():
                key = (restriction.get("group") or "").strip().lower()
                exception_slots_by_group[key] = set(restriction.get("exception_slots") or [])
                break_days_by_group[key] = set(restriction.get("break_days") or [])

        for (group, day), group_activities in by_group_day.items():
            group_key = (group or "").strip().lower()
            if breaks_out is not None and any(
                str(item[0]).strip().casefold() == group_key
                and str(item[1]).strip().casefold() == str(day).strip().casefold()
                for item in breaks_out
            ):
                continue
            if day in break_days_by_group.get(group_key, set()):
                continue
            if group_key not in self._AUTO_BREAK_GROUPS:
                continue

            exceptions = exception_slots_by_group.get(group_key, set())
            # Les classes marcades com a excepció (permeses fora de l'horari
            # habitual del grup) no compten per calcular la franja del dia,
            # perquè no desplacin el descans fora de lloc. La Tutoria no és
            # lectiva i tampoc no ha de comptar com a classe per al descans.
            span_activities = [
                activity
                for activity in group_activities
                if f"{activity.day} {activity.start}" not in exceptions
                and not is_non_lective_tutoria(activity.subject, activity.group)
            ]
            if not span_activities:
                continue

            start_indices = [hour_index[a.start] for a in span_activities]
            end_indices = [hour_index[a.start] + (a.duration or 1) for a in span_activities]
            day_start_idx = min(start_indices)
            day_end_idx = max(end_indices)

            # Només cal pati si hi ha més de 4 h de classe seguides.
            occupied = sorted({i for a in span_activities
                               for i in range(hour_index[a.start], hour_index[a.start] + max(a.duration or 1, 1))})
            has_natural_half_hour_break = any(
                right - left == 2
                for left, right in zip(occupied, occupied[1:])
            )
            if has_natural_half_hour_break:
                continue
            runs, run_start, previous = [], None, None
            for i in occupied:
                if run_start is None:
                    run_start = i
                elif i != previous + 1:
                    runs.append((run_start, previous + 1))
                    run_start = i
                previous = i
            if run_start is not None:
                runs.append((run_start, previous + 1))
            longest = max(runs, key=lambda r: r[1] - r[0])
            if longest[1] - longest[0] < self._AUTO_BREAK_MIN_RUN_SLOTS:
                continue

            window_start_idx = day_start_idx + 2  # 1h després de començar
            window_end_idx = day_end_idx - 3  # 1h30 abans d'acabar

            if midday_idx is not None:
                if group_key in self._MORNING_BREAK_GROUPS:
                    window_end_idx = min(window_end_idx, midday_idx - 1)
                elif group_key in self._AFTERNOON_BREAK_GROUPS:
                    window_start_idx = max(window_start_idx, midday_idx)

            if window_start_idx > window_end_idx or window_start_idx >= len(hour_names):
                continue  # no hi ha prou marge aquell dia

            # El pati s'obre en una frontera entre dues classes (mai a mig d'una
            # classe), dins la finestra permesa i el més a prop possible del
            # mig de la tirada seguida més llarga.
            middle = (longest[0] + longest[1]) / 2
            boundaries = [
                hour_index[a.start]
                for a in span_activities
                if max(window_start_idx, longest[0] + 1) <= hour_index[a.start] <= min(window_end_idx, longest[1] - 1)
                and any(hour_index[o.start] + max(o.duration or 1, 1) == hour_index[a.start] for o in span_activities)
            ]
            if not boundaries:
                continue  # no es pot obrir el pati sense tallar una classe

            # El pati és obligatori: es prova a cada frontera possible, primer
            # desplaçant 30 min més tard les classes posteriors i, si no es pot
            # (classe fixa, professor no disponible, fi del dia), avançant 30 min
            # les anteriors quan el dia no comença a la primera franja.
            opened = False
            for insertion_idx in sorted(set(boundaries), key=lambda idx: (abs(idx - middle), idx)):
                tail = sorted(
                    (activity for activity in span_activities if hour_index[activity.start] >= insertion_idx),
                    key=lambda a: hour_index[a.start],
                    reverse=True,
                )
                head = sorted(
                    (activity for activity in span_activities if hour_index[activity.start] < insertion_idx),
                    key=lambda a: hour_index[a.start],
                )
                attempts = []
                if tail and not any(hour_index[a.start] + 1 + (a.duration or 1) > len(hour_names) for a in tail) \
                        and self._chain_shift_is_safe(activities, tail, hour_names, hour_index):
                    attempts.append((tail, 1, insertion_idx))
                if head and min(hour_index[a.start] for a in head) >= 1:
                    attempts.append((head, -1, insertion_idx - 1))
                for to_shift, step, free_idx in attempts:
                    previous_starts = [(a, a.start) for a in to_shift]
                    for a in to_shift:
                        a.start = hour_names[hour_index[a.start] + step]
                    if self._teacher_overlap_after_shift(activities, to_shift, hour_index) or (
                        engine is not None and validated_keys() - baseline_keys
                    ):
                        for a, start in previous_starts:
                            a.start = start
                        continue
                    # El pati queda posat per defecte; el botó «Descans» s'activarà en
                    # acceptar la proposta (no abans: cada proposta té els seus patis).
                    if breaks_out is not None:
                        breaks_out[:] = [item for item in breaks_out if item[:2] != (group, day)]
                        breaks_out.append((group, day, f"{day} {hour_names[free_idx]}"))
                    opened = True
                    break
                if opened:
                    break

        return activities


    def compact_active_schedule(self) -> Dict[str, Any]:
        """Elimina els forats de l'horari actiu ('sense buits')."""
        current_activities = list(self._scheduler_engine.state.all())
        compacted_activities, moved_ids = self._compact_activities(current_activities)

        candidate_schedule = self._build_schedule(compacted_activities)
        conflicts = self._scheduler_engine.validate(candidate_schedule)
        if conflicts:
            return {
                "ok": False,
                "error": "compaction_conflict",
                "conflicts": serialize_conflicts(conflicts),
            }

        self._scheduler_engine.load(candidate_schedule)
        self._persist_active_schedule(clear_proposal=False)
        return {
            "ok": True,
            "moved": moved_ids,
            "activities": [serialize_activity(activity) for activity in compacted_activities],
            "conflicts": [],
        }

    def compact_proposal(self, proposal_id: str) -> Dict[str, Any]:
        """Elimina els forats d'una proposta generada ('sense buits')."""
        proposal = self._proposal_store.get(proposal_id)
        if proposal is None:
            raise LookupError("proposal_not_found")

        compacted_activities, moved_ids = self._compact_activities(list(proposal.activities))
        candidate_schedule = self._build_schedule(compacted_activities)
        conflicts = self._scheduler_engine.validate(candidate_schedule)
        if conflicts:
            return {
                "ok": False,
                "error": "compaction_conflict",
                "conflicts": serialize_conflicts(conflicts),
                "proposal": serialize_proposal(proposal),
            }

        updated_proposal = ScheduleProposal(
            id=proposal.id,
            activities=compacted_activities,
            score=proposal.score,
            conflicts=[],
            warnings=proposal.warnings,
            score_breakdown=getattr(proposal, "score_breakdown", None),
            metadata=dict(proposal.metadata or {}),
        )
        self._proposal_store[proposal_id] = updated_proposal
        self._persist_proposal_state(
            updated_proposal,
            self._load_snapshot().generation_stats,
            list((updated_proposal.metadata or {}).get("unscheduled_activities", [])),
        )
        return {
            "ok": True,
            "moved": moved_ids,
            "proposal": serialize_proposal(updated_proposal),
            "conflicts": [],
        }

    def _persist_active_schedule(self, clear_proposal: bool) -> None:
        if self._working_timetable_repo is None:
            return

        previous = self._load_snapshot()
        self._working_timetable_repo.save_snapshot(
            WorkingTimetableSnapshot(
                active_schedule=[serialize_activity(activity) for activity in self._scheduler_engine.state.all()],
                current_proposal=None if clear_proposal else previous.current_proposal,
                generation_stats=None if clear_proposal else previous.generation_stats,
                unscheduled_activities=[] if clear_proposal else previous.unscheduled_activities,
                metadata={**previous.metadata, "last_source": "active_schedule"},
            )
        )