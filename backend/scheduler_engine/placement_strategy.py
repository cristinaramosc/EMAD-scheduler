from __future__ import annotations

import re
from abc import ABC, abstractmethod
from functools import lru_cache
from typing import List, Optional, Sequence, Tuple

try:
    from models.teaching_block import TeachingBlock
except ModuleNotFoundError:  # pragma: no cover
    from backend.models.teaching_block import TeachingBlock
from .constraints.group_time_window import get_group_time_window
from .constraints.group_max_days import get_group_max_days
from .constraints.group_same_subject_day import (
    group_break_between,
    is_support_pair,
    is_split_allowed,
    is_unconditionally_repeatable_subject,
    split_allowed_keys,
)
from .constraints.teacher_max_attendance_days import get_teacher_max_attendance_days
from .constraints.teacher_max_days import get_teacher_max_days
try:
    from backend.services.lunch import lunch_broken
except ModuleNotFoundError:  # pragma: no cover
    from services.lunch import lunch_broken
from .constraints.teacher_max_span import get_teacher_max_span
from .subject_utils import is_non_class_subject, is_non_lective_tutoria
from .models import GenerationContext, ScheduledActivity, TimeSlot
from .quarter_utils import group_names, is_valid_quarter_pair, normalize_group_name, parent_and_quarter as _parent_and_quarter, quarter_suffix
from .shared_group_rules import GroupDayInterval, is_shared_gi_gp_day_edge, is_shared_gi_gp_group
from .teacher_utils import teacher_label, teacher_names


class PlacementStrategy(ABC):
    """Decides where a TeachingBlock should be placed in a generation pass."""

    @abstractmethod
    def place(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        current_scheduled_activities: Sequence[ScheduledActivity],
        excluded_days: Optional[set] = None,
    ) -> Optional[ScheduledActivity]:
        """Return a scheduled activity or None when no placement is possible.

        `excluded_days` lists day indices to skip entirely — used to force
        the blocks of a single requirement onto distinct days when it has
        been split to satisfy a "days to spread across" restriction."""
        raise NotImplementedError

    def explain_failure(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        current_scheduled_activities: Sequence[ScheduledActivity],
    ) -> List[str]:
        """Return every distinct reason placement failed, in Catalan.

        Optional to override. Strategies that don't implement this simply
        provide no explanation, keeping the base contract backward compatible.
        """
        return []


class GreedyPlacementStrategy(PlacementStrategy):
    """A deterministic first-valid-slot placement strategy."""

    _DAY_NAMES_CA = ["dilluns", "dimarts", "dimecres", "dijous", "divendres", "dissabte", "diumenge"]

    def place(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        current_scheduled_activities: Sequence[ScheduledActivity],
        excluded_days: Optional[set] = None,
    ) -> Optional[ScheduledActivity]:
        # El dinar del professorat es té en compte en col·locar (pot fer triar un
        # altre dia); només se cedeix si d'una altra manera la classe no hi cap.
        placement = self._place_strict_then_relaxed(teaching_block, context, current_scheduled_activities, excluded_days)
        if placement is None:
            context.configuration["_lunch_relaxed_now"] = True
            try:
                placement = self._place_strict_then_relaxed(
                    teaching_block, context, current_scheduled_activities, excluded_days
                )
            finally:
                context.configuration["_lunch_relaxed_now"] = False
        return placement

    def _place_strict_then_relaxed(self, teaching_block, context, current_scheduled_activities, excluded_days):
        """Primer amb tots els límits; només si no hi cap i la generació ho
        permet (`relax_attendance_days`), cedeix el màxim de dies d'assistència."""
        placement = self._place_core(teaching_block, context, current_scheduled_activities, excluded_days)
        if (
            placement is None
            and context.configuration.get("teacher_max_span_constraints")
            and not context.configuration.get("teacher_max_span_strict")
        ):
            # L'amplada màxima del dia del professor és una preferència forta:
            # s'intenta complir, però no pot deixar una classe sense col·locar.
            context.configuration["_span_relaxed_now"] = True
            try:
                placement = self._place_core(teaching_block, context, current_scheduled_activities, excluded_days)
            finally:
                context.configuration["_span_relaxed_now"] = False
        if placement is not None or not context.configuration.get("relax_attendance_days"):
            return placement
        context.configuration["_attendance_relaxed_now"] = True
        try:
            return self._place_core(teaching_block, context, current_scheduled_activities, excluded_days)
        finally:
            context.configuration["_attendance_relaxed_now"] = False

    def _place_core(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        current_scheduled_activities: Sequence[ScheduledActivity],
        excluded_days: Optional[set] = None,
    ) -> Optional[ScheduledActivity]:
        required_slots = teaching_block.duration_blocks or 1
        existing_activities = list(context.existing_scheduled_activities) + list(context.fixed_activities)
        all_activities = list(existing_activities) + list(current_scheduled_activities)
        activities_by_day: dict[int, list[ScheduledActivity]] = {}
        for activity in all_activities:
            activities_by_day.setdefault(activity.day, []).append(activity)
        group_activities_by_day = self._group_relevant_activities(
            teaching_block, all_activities
        )

        preferred = self._try_quarter_pair_slot(
            teaching_block, context, all_activities, required_slots, excluded_days
        )
        if preferred is not None:
            return preferred

        # Parelles que han d'anar juntes (consecutives declarades a
        # "Consecutiva amb" i 1Q/2Q del mateix professor): si la parella ja
        # és col·locada, s'hi enganxa; si no, es tria per a aquest bloc una
        # franja on la parella també hi càpiga.
        pending_partners = self._pending_pair_partners(teaching_block, context, all_activities)
        placed_partner = self._try_placed_consecutive_partner_slot(
            teaching_block, context, current_scheduled_activities, excluded_days
        )
        if placed_partner is not None:
            return placed_partner
        if pending_partners:
            joint = self._try_joint_pair_slot(
                teaching_block,
                context,
                current_scheduled_activities,
                all_activities,
                required_slots,
                excluded_days,
                pending_partners,
            )
            if joint is not None:
                return joint

        # Si l'assignatura és 1Q/2Q però no s'ha trobat cap parella amb qui
        # compartir franja, es prioritza col·locar-la a la primera o última
        # hora del dia (per no deixar-la enmig d'un dia, ja que només
        # s'imparteix mig curs i deixaria un forat estrany la resta de
        # l'any).
        metadata = teaching_block.metadata or {}
        candidate_group = metadata.get("group_id") or metadata.get("group")
        candidate_subject = metadata.get("subject")
        if candidate_group is not None:
            _, candidate_quarter = _parent_and_quarter(candidate_group, candidate_subject)
            if candidate_quarter is not None:
                edge = self._try_day_edge_slot(
                    teaching_block, context, all_activities, required_slots, excluded_days
                )
                if edge is not None:
                    return edge

        best_candidate = None
        best_key = None

        for day in context.school_calendar.days:
            if excluded_days and day in excluded_days:
                continue

            if teaching_block.fixed_day and not teaching_block.fixed_start and self._day_name(day) != teaching_block.fixed_day.strip().lower():
                continue

            day_activities = activities_by_day.get(day, ())
            for slot in context.school_calendar.periods_for_day(day):
                if self._is_blocked(slot, context.blocked_time_slots):
                    continue

                if not self._fits_in_day(slot, required_slots, context.school_calendar.periods_per_day):
                    continue

                if self._group_conflict_exists(
                    teaching_block,
                    slot,
                    group_activities_by_day.get(day, ()),
                    context,
                    group_overlap_prechecked=True,
                ):
                    continue

                if self._group_daily_gap_limit_conflict_exists(teaching_block, slot, day_activities, context):
                    continue

                if self._teacher_conflict_exists(teaching_block, slot, day_activities):
                    continue

                if self._group_time_window_conflict_exists(teaching_block, slot, context):
                    continue

                if self._group_max_days_conflict_exists(teaching_block, slot, all_activities, context):
                    continue
                if self._assignment_max_days_conflict_exists(teaching_block, slot, all_activities):
                    continue
                if self._teacher_max_days_conflict_exists(teaching_block, slot, all_activities, context):
                    continue
                if self._teacher_span_conflict_exists(teaching_block, slot, all_activities, context):
                    continue
                if self._teacher_lunch_conflict_exists(teaching_block, slot, all_activities, context):
                    continue

                if self._room_conflict_exists(teaching_block, slot, day_activities, context):
                    continue

                edge_penalty = (
                    1
                    if self._shared_group_day_edge_conflict_exists(
                        teaching_block, slot, required_slots, day_activities
                    )
                    else 0
                )
                key = (
                    edge_penalty,
                    *self._slot_preference_key(teaching_block, day, slot, day_activities, context),
                )
                if best_key is None or key < best_key:
                    best_key = key
                    best_candidate = ScheduledActivity(
                        teaching_block=teaching_block,
                        day=day,
                        start_timeslot=slot,
                        duration=required_slots,
                        room_id=teaching_block.preferred_room_id,
                        teacher_id=teaching_block.preferred_teacher_id,
                        group_id=(
                            teaching_block.metadata.get("group_id")
                            or teaching_block.metadata.get("group")
                            if teaching_block.metadata
                            else None
                        ),
                    )

        if best_candidate is not None:
            return best_candidate

        return None

    @staticmethod
    def _preferred_day_penalty(teaching_block: TeachingBlock, day: int, context: GenerationContext) -> int:
        """0 si el dia és un dels preferits de l'assignatura (o si no en té), 1 si no.
        És una preferència: el col·locador només la fa servir per triar entre franges
        vàlides, mai per rebutjar-ne cap, i no accepta per això un forat de més d'una franja."""
        preferred = str((teaching_block.metadata or {}).get("preferred_days") or "").strip()
        if not preferred or not (context.configuration or {}).get("use_preferred_days", True):
            return 0
        day_names = [str(name).strip().casefold() for name in (context.configuration or {}).get("day_names") or []]
        wanted = {item.strip().casefold() for item in re.split(r"[,;/+]", preferred) if item.strip()}
        indexes = {position for position, name in enumerate(day_names) if name in wanted}
        return 0 if not indexes or day in indexes else 1

    def _slot_preference_key(
        self,
        teaching_block: TeachingBlock,
        day: int,
        slot: TimeSlot,
        all_activities: Sequence[ScheduledActivity],
        context: GenerationContext,
    ) -> tuple:
        # L'excés d'amplada del dia del professor va primer: a la passada estricta
        # sempre és 0 (no canvia res); a la de relaxació tria l'excés mínim.
        return (
            self._teacher_span_excess(teaching_block, day, slot.period, all_activities, context),
        ) + self._slot_preference_key_base(teaching_block, day, slot, all_activities, context)

    def _slot_preference_key_base(
        self,
        teaching_block: TeachingBlock,
        day: int,
        slot: TimeSlot,
        all_activities: Sequence[ScheduledActivity],
        context: GenerationContext,
    ) -> tuple:
        group_id = None
        if teaching_block.metadata:
            group_id = teaching_block.metadata.get("group_id") or teaching_block.metadata.get("group")

        if self._is_shared_gp_gi_group(group_id):
            preferred_day = self._preferred_day_penalty(teaching_block, day, context)
            gap_slots, _ = self._daily_gap_counts(
                group_id, day, slot, teaching_block.duration_blocks or 1, all_activities
            )
            is_day_edge = (
                slot.period == 0
                or slot.period + (teaching_block.duration_blocks or 1)
                >= context.school_calendar.periods_per_day
            )
            preferred_start = self._preferred_group_start_period(group_id, context)
            if preferred_start is not None:
                afternoon_rank = 0 if slot.period == preferred_start else 1 if slot.period > preferred_start else 2
                delta = abs(slot.period - preferred_start)
            else:
                afternoon_rank = 1
                delta = 0

            return (
                0 if preferred_day == 0 or is_day_edge else 1,
                preferred_day,
                0 if is_day_edge else 1,
                1 if gap_slots > 1 else 0,
                gap_slots,
                self._teacher_gap_penalty(teaching_block, day, slot, all_activities, context),
                self._teacher_split_day_penalty(teaching_block, day, slot, all_activities, context),
                afternoon_rank,
                delta,
                day,
                slot.period,
            )

        # Preferència (no restricció dura): que un professor no tingui, el
        # mateix dia, classes de matí i de tarda (dia partit).
        teacher_split = self._teacher_split_day_penalty(teaching_block, day, slot, all_activities, context)

        morning_latest = self._morning_group_latest_start_period(group_id, context)
        if morning_latest is not None:
            morning_rank = 0 if slot.period <= morning_latest else 1
            morning_delta = abs(slot.period - morning_latest)
            gap_slots, _ = self._daily_gap_counts(group_id, day, slot, teaching_block.duration_blocks or 1, all_activities)
            preferred_day = self._preferred_day_penalty(teaching_block, day, context)
            return (morning_rank, 1 if gap_slots > 1 else 0, preferred_day, gap_slots, self._teacher_gap_penalty(teaching_block, day, slot, all_activities, context), morning_delta, teacher_split, day, slot.period)

        preferred_start = self._preferred_group_start_period(group_id, context)
        if preferred_start is not None:
            afternoon_rank = 0 if slot.period == preferred_start else 1 if slot.period > preferred_start else 2
            delta = abs(slot.period - preferred_start)
        else:
            afternoon_rank = 1
            delta = 0

        gap_slots, _ = self._daily_gap_counts(group_id, day, slot, teaching_block.duration_blocks or 1, all_activities)
        preferred_day = self._preferred_day_penalty(teaching_block, day, context)
        return (afternoon_rank, 1 if gap_slots > 1 else 0, preferred_day, gap_slots, self._teacher_gap_penalty(teaching_block, day, slot, all_activities, context), delta, teacher_split, day, slot.period)

    @staticmethod
    def _is_shared_gp_gi_group(group_id: Optional[str]) -> bool:
        return is_shared_gi_gp_group(group_id)

    def _shared_group_day_edge_conflict_exists(
        self,
        teaching_block: TeachingBlock,
        slot: TimeSlot,
        required_slots: int,
        activities: Sequence[ScheduledActivity],
    ) -> bool:
        metadata = teaching_block.metadata or {}
        group_id = metadata.get("group_id") or metadata.get("group")
        candidate_groups = set(group_names(group_id))
        if not candidate_groups.intersection({"gi", "gp"}):
            return False

        subject = metadata.get("subject")
        if (
            metadata.get("synthetic")
            or is_non_class_subject(subject)
            or is_non_lective_tutoria(subject, group_id)
        ):
            return False

        intervals: list[GroupDayInterval] = []
        for activity in activities:
            if activity.day != slot.day or self._is_synthetic_activity(activity):
                continue
            activity_metadata = activity.teaching_block.metadata or {}
            activity_group = activity.group_id or activity_metadata.get("group_id") or activity_metadata.get("group")
            activity_subject = activity_metadata.get("subject")
            if (
                not activity_group
                or is_non_class_subject(activity_subject)
                or is_non_lective_tutoria(activity_subject, activity_group)
            ):
                continue
            intervals.append(
                (
                    activity_group,
                    activity.day,
                    activity.start_timeslot.period,
                    activity.duration,
                )
            )

        intervals.append((group_id, slot.day, slot.period, required_slots))
        for activity_group, day, start, duration in intervals:
            if day != slot.day or not is_shared_gi_gp_group(activity_group):
                continue
            if not is_shared_gi_gp_day_edge(
                activity_group,
                day,
                start,
                duration,
                intervals,
            ):
                return True
        return False

    def _morning_group_latest_start_period(
        self,
        group_id: Optional[str],
        context: GenerationContext,
    ) -> Optional[int]:
        if not group_id:
            return None

        morning_groups = {"1r apgi", "2n apgi", "2n com", "pfi"}
        normalized = {normalize_group_name(name) for name in group_names(group_id)}
        if not normalized.intersection(morning_groups):
            return None

        hour_names = context.configuration.get("hour_names") or []
        for index, hour_name in enumerate(hour_names):
            if (hour_name or "").strip() == "10:00":
                return index
            if (hour_name or "").strip().startswith("10:"):
                return index

        return 4 if context.school_calendar.periods_per_day >= 5 else None

    def _preferred_group_start_period(self, group_id: Optional[str], context: GenerationContext) -> Optional[int]:
        if not group_id:
            return None

        normalized = {normalize_group_name(name) for name in group_names(group_id)}
        if not normalized:
            return None

        if not ({"comu", "comú", "gp", "gi"} & normalized):
            return None

        hour_names = context.configuration.get("hour_names") or []
        for index, hour_name in enumerate(hour_names):
            if (hour_name or "").strip() == "15:00":
                return index
            if (hour_name or "").strip().startswith("15:"):
                return index

        return 14 if context.school_calendar.periods_per_day >= 15 else None

    def _daily_gap_counts(
        self,
        group_id: Optional[str],
        day: int,
        slot: TimeSlot,
        required_slots: int,
        all_activities: Sequence[ScheduledActivity],
    ) -> tuple[int, int]:
        if not group_id:
            return 0, 0

        intervals = []
        blocked_periods: set = set()
        for activity in all_activities:
            if activity.day != day:
                continue
            if not self._groups_overlap(group_id, activity.group_id):
                continue
            span = (activity.start_timeslot.period, activity.start_timeslot.period + activity.duration)
            if self._is_synthetic_activity(activity):
                # Franja no disponible del grup (p. ex. dinar): no és classe ni forat.
                blocked_periods.update(range(*span))
                continue
            intervals.append(span)

        intervals.append((slot.period, slot.period + required_slots))
        intervals.sort()

        merged_intervals = []
        for start, end in intervals:
            if merged_intervals and start <= merged_intervals[-1][1]:
                previous_start, previous_end = merged_intervals[-1]
                merged_intervals[-1] = (previous_start, max(previous_end, end))
            else:
                merged_intervals.append((start, end))

        gap_slots = 0
        gap_windows = 0
        for index in range(1, len(merged_intervals)):
            gap = sum(
                1
                for period in range(merged_intervals[index - 1][1], merged_intervals[index][0])
                if period not in blocked_periods
            )
            if gap > 0:
                gap_slots += gap
                gap_windows += 1

        return gap_slots, gap_windows

    def _teacher_gap_penalty(
        self,
        teaching_block: TeachingBlock,
        day: int,
        slot: TimeSlot,
        all_activities: Sequence[ScheduledActivity],
        context: GenerationContext,
    ) -> int:
        """Variació de franges buides internes (forats) a l'horari del professor
        aquell dia si s'hi col·loca el bloc: negatiu si en tapa, 0 si no en
        crea. Cada forat admet una franja lliure; al migdia (12:00-15:00), tres
        (dinar). Així es prefereixen franges que enganxen el bloc a les altres
        classes del professor."""
        teachers = {name.casefold() for name in teacher_names(teaching_block.preferred_teacher_id)}
        if not teachers:
            return 0
        if teachers <= set(context.configuration.get("teacher_split_shift") or ()):
            return 0  # jornada partida: els forats no es penalitzen
        hour_names = [str(name or "").strip() for name in (context.configuration.get("hour_names") or [])]
        midday_from = hour_names.index("12:00") if "12:00" in hour_names else 8
        midday_to = hour_names.index("15:00") if "15:00" in hour_names else 14

        occupied = set()
        for activity in all_activities:
            if activity.day != day or self._is_synthetic_activity(activity):
                continue
            if teachers.isdisjoint({name.casefold() for name in teacher_names(activity.teacher_id)}):
                continue
            first = activity.start_timeslot.period
            occupied.update(range(first, first + max(int(activity.duration or 1), 1)))
        if not occupied:
            return 0

        def cost(periods: set) -> int:
            low, high = min(periods), max(periods)
            total, run = 0, 0
            for period in range(low, high + 2):
                if period <= high and period not in periods:
                    run += 1
                    continue
                if run:
                    start = period - run
                    midday = start >= midday_from and period <= midday_to
                    total += max(0, run - (3 if midday else 1))
                    run = 0
            return total

        duration = max(int(teaching_block.duration_blocks or 1), 1)
        candidate = set(range(slot.period, slot.period + duration))
        return cost(occupied | candidate) - cost(occupied)

    _AFTERNOON_STARTS_AT = "14:30"

    def _teacher_split_day_penalty(
        self,
        teaching_block: TeachingBlock,
        day: int,
        slot: TimeSlot,
        all_activities: Sequence[ScheduledActivity],
        context: GenerationContext,
    ) -> int:
        """1 si col·locar el bloc aquest dia deixaria el professor amb classes
        de matí i de tarda el mateix dia (un forat gran al mig); 0 si no.
        Sense noms d'hora al context no fa res."""
        hour_names = [str(name or "").strip() for name in (context.configuration.get("hour_names") or [])]
        if self._AFTERNOON_STARTS_AT not in hour_names:
            return 0
        boundary = hour_names.index(self._AFTERNOON_STARTS_AT)

        teachers = {name.casefold() for name in teacher_names(teaching_block.preferred_teacher_id)}
        if not teachers:
            return 0
        if teachers <= set(context.configuration.get("teacher_split_shift") or ()):
            return 0  # jornada partida: matí i tarda el mateix dia és vàlid

        candidate_is_afternoon = slot.period >= boundary
        same_half = False
        for activity in all_activities:
            if activity.day != day:
                continue
            if self._is_synthetic_activity(activity):
                continue
            activity_teachers = {name.casefold() for name in teacher_names(activity.teacher_id)}
            if teachers.isdisjoint(activity_teachers):
                continue
            if (activity.start_timeslot.period >= boundary) != candidate_is_afternoon:
                return 2
            same_half = True
        return 0 if same_half else 1

    def _group_daily_gap_limit_conflict_exists(
        self,
        teaching_block: TeachingBlock,
        start_slot: TimeSlot,
        activities: Sequence[ScheduledActivity],
        context: GenerationContext,
    ) -> bool:
        if teaching_block.fixed and teaching_block.fixed_day and teaching_block.fixed_start:
            return False

        group_id = None
        if teaching_block.metadata:
            group_id = teaching_block.metadata.get("group_id") or teaching_block.metadata.get("group")
        if not group_id:
            return False

        required_slots = teaching_block.duration_blocks or 1

        # Els forats es compten per quadrimestre: una classe d'1Q i una de 2Q no
        # se solapen, i una no ha de tapar el forat que l'altra deixa al seu.
        def quarter_of(group, subject):
            return _parent_and_quarter(group, subject)[1]

        candidate_quarter = quarter_of(group_id, (teaching_block.metadata or {}).get("subject"))
        quarters_in_play = {candidate_quarter} - {None}
        for activity in activities:
            if activity.day == start_slot.day and self._groups_overlap(group_id, activity.group_id):
                quarters_in_play.add(quarter_of(activity.group_id, (activity.teaching_block.metadata or {}).get("subject")))
        quarters_in_play -= {None}

        views = sorted(quarters_in_play) or [None]
        for view in views:
            if view is not None and candidate_quarter not in (None, view):
                continue
            visible = activities if view is None else [
                activity
                for activity in activities
                if quarter_of(activity.group_id, (activity.teaching_block.metadata or {}).get("subject")) in (None, view)
            ]
            gap_slots, _gap_windows = self._daily_gap_counts(group_id, start_slot.day, start_slot, required_slots, visible)
            # Regla única per a tots els grups: com a màxim una franja lliure al
            # dia (pati o descans); les franges no disponibles no compten.
            if gap_slots > 1:
                return True
        return False

    @staticmethod
    def _is_synthetic_activity(activity: ScheduledActivity) -> bool:
        """Les franges bloquejades per no disponibilitat (de grup o de
        professor) es modelen com a activitats sintètiques: no són classes i
        no han de comptar com a dia utilitzat en els màxims de dies."""
        return bool(
            (activity.metadata or {}).get("synthetic")
            or (activity.teaching_block.metadata or {}).get("synthetic")
        )

    @lru_cache(maxsize=4096)
    def _groups_overlap(self, parent_a: str, parent_b: str) -> bool:
        names_a = set(group_names(parent_a)) or {parent_a}
        names_b = set(group_names(parent_b)) or {parent_b}
        return bool(names_a & names_b)

    def _group_relevant_activities(
        self,
        teaching_block: TeachingBlock,
        activities: Sequence[ScheduledActivity],
    ) -> dict[int, list[ScheduledActivity]]:
        metadata = teaching_block.metadata or {}
        group_id = metadata.get("group_id") or metadata.get("group")
        if not group_id:
            return {}

        candidate_parent, _ = _parent_and_quarter(group_id, metadata.get("subject"))
        relevant: dict[int, list[ScheduledActivity]] = {}
        for activity in activities:
            existing_subject = (activity.teaching_block.metadata or {}).get("subject")
            activity_parent, _ = _parent_and_quarter(activity.group_id, existing_subject)
            if self._groups_overlap(activity_parent, candidate_parent):
                relevant.setdefault(activity.day, []).append(activity)
        return relevant

    def _group_conflict_slots(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        activities_by_day: dict[int, Sequence[ScheduledActivity]],
    ) -> set[tuple[int, int]]:
        metadata = teaching_block.metadata or {}
        group_id = metadata.get("group_id") or metadata.get("group")
        if not group_id:
            return set()

        required_slots = teaching_block.duration_blocks or 1
        candidate_subject = metadata.get("subject")
        candidate_subject_key = normalize_group_name(candidate_subject)
        candidate_parent, _ = _parent_and_quarter(group_id, candidate_subject)
        raw_split_groups = context.configuration.get("split_groups") or set()
        split_groups = {normalize_group_name(name) for name in raw_split_groups}
        group_is_split = candidate_parent in split_groups or normalize_group_name(group_id) in split_groups
        candidate_teacher_ids = set(teacher_names(teaching_block.preferred_teacher_id))
        candidate_room = teaching_block.preferred_room_id
        conflict_slots: set[tuple[int, int]] = set()

        for day, activities in activities_by_day.items():
            slots = [
                slot.period
                for slot in context.school_calendar.periods_for_day(day)
                if self._fits_in_day(slot, required_slots, context.school_calendar.periods_per_day)
            ]
            for activity in activities:
                existing_subject = (activity.teaching_block.metadata or {}).get("subject")
                if candidate_subject_key and candidate_subject_key == normalize_group_name(existing_subject):
                    if not self._declared_consecutive_pair(
                        teaching_block,
                        existing_subject,
                        activity.group_id,
                        activity.teacher_id,
                        context,
                    ):
                        conflict_slots.update((day, period) for period in slots)
                        continue

                if is_valid_quarter_pair(
                    group_id, candidate_subject, activity.group_id, existing_subject
                ):
                    continue

                if group_is_split:
                    activity_teacher_ids = teacher_names(activity.teacher_id)
                    different_teacher = (
                        bool(candidate_teacher_ids)
                        and bool(activity_teacher_ids)
                        and candidate_teacher_ids.isdisjoint(activity_teacher_ids)
                    )
                    different_room = (
                        candidate_room
                        and activity.room_id
                        and candidate_room != activity.room_id
                    )
                    if different_teacher and different_room:
                        continue

                activity_start = activity.start_timeslot.period
                activity_end = activity_start + activity.duration
                conflict_slots.update(
                    (day, period)
                    for period in slots
                    if period < activity_end and period + required_slots > activity_start
                )

        return conflict_slots

    def _teacher_conflict_slots(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        activities: Sequence[ScheduledActivity],
    ) -> set[tuple[int, int]]:
        teacher_ids = set(teacher_names(teaching_block.preferred_teacher_id))
        if not teacher_ids:
            return set()

        required_slots = teaching_block.duration_blocks or 1
        metadata = teaching_block.metadata or {}
        candidate_group = metadata.get("group_id") or metadata.get("group")
        candidate_subject = metadata.get("subject")
        candidate_quarter = quarter_suffix(candidate_subject) or quarter_suffix(candidate_group)
        conflict_slots: set[tuple[int, int]] = set()

        for activity in activities:
            if not teacher_ids.intersection(teacher_names(activity.teacher_id)):
                continue
            activity_start = activity.start_timeslot.period
            activity_end = activity_start + activity.duration
            activity_metadata = activity.teaching_block.metadata or {}
            existing_subject = activity_metadata.get("subject")
            existing_quarter = quarter_suffix(existing_subject) or quarter_suffix(activity.group_id)
            quarter_exception = (
                candidate_quarter is not None
                and existing_quarter is not None
                and existing_quarter != candidate_quarter
            )
            if quarter_exception:
                continue

            for slot in context.school_calendar.periods_for_day(activity.day):
                if (
                    self._fits_in_day(slot, required_slots, context.school_calendar.periods_per_day)
                    and slot.period < activity_end
                    and slot.period + required_slots > activity_start
                ):
                    conflict_slots.add((activity.day, slot.period))

        return conflict_slots

    def _try_day_edge_slot(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        all_activities: Sequence[ScheduledActivity],
        required_slots: int,
        excluded_days: Optional[set],
    ) -> Optional[ScheduledActivity]:
        """Per a assignatures 1Q/2Q sense parella, prova primer l'última
        franja vàlida del dia i després la primera, abans de fer la cerca
        general (que aniria omplint des de la primera franja lliure
        qualsevol). Això evita deixar l'assignatura enmig del dia, on
        deixaria un forat estrany quan no s'imparteix (és de mig curs)."""
        days = context.school_calendar.days
        group_id = (teaching_block.metadata or {}).get("group_id") or (teaching_block.metadata or {}).get("group")
        if self._is_shared_gp_gi_group(group_id):
            days = sorted(
                days,
                key=lambda day: (self._preferred_day_penalty(teaching_block, day, context), day),
            )

        for day in days:
            if excluded_days and day in excluded_days:
                continue
            if teaching_block.fixed_day and not teaching_block.fixed_start and self._day_name(day) != teaching_block.fixed_day.strip().lower():
                continue

            day_slots = context.school_calendar.periods_for_day(day)
            if len(day_slots) < required_slots:
                continue

            last_fit_slot = day_slots[len(day_slots) - required_slots]
            first_fit_slot = day_slots[0]
            candidate_slots = [last_fit_slot] if last_fit_slot == first_fit_slot else [last_fit_slot, first_fit_slot]

            for slot in candidate_slots:
                if self._is_blocked(slot, context.blocked_time_slots):
                    continue
                if not self._fits_in_day(slot, required_slots, context.school_calendar.periods_per_day):
                    continue
                if self._group_conflict_exists(teaching_block, slot, all_activities, context):
                    continue
                if self._shared_group_day_edge_conflict_exists(
                    teaching_block, slot, required_slots, all_activities
                ):
                    continue
                if self._group_daily_gap_limit_conflict_exists(teaching_block, slot, all_activities, context):
                    continue
                if self._teacher_conflict_exists(teaching_block, slot, all_activities):
                    continue
                if self._group_time_window_conflict_exists(teaching_block, slot, context):
                    continue
                if self._group_max_days_conflict_exists(teaching_block, slot, all_activities, context):
                    continue
                if self._assignment_max_days_conflict_exists(teaching_block, slot, all_activities):
                    continue
                if self._teacher_max_days_conflict_exists(teaching_block, slot, all_activities, context):
                    continue
                if self._teacher_span_conflict_exists(teaching_block, slot, all_activities, context):
                    continue
                if self._teacher_lunch_conflict_exists(teaching_block, slot, all_activities, context):
                    continue
                if self._room_conflict_exists(teaching_block, slot, all_activities, context):
                    continue

                return ScheduledActivity(
                    teaching_block=teaching_block,
                    day=day,
                    start_timeslot=slot,
                    duration=required_slots,
                    room_id=teaching_block.preferred_room_id,
                    teacher_id=teaching_block.preferred_teacher_id,
                    group_id=(teaching_block.metadata or {}).get("group_id")
                    or (teaching_block.metadata or {}).get("group"),
                )

        return None

    @staticmethod
    def _partners_of(teaching_block: TeachingBlock, context: GenerationContext) -> list:
        partners = (context.configuration or {}).get("pair_partners") or {}
        return partners.get(teaching_block.id) or []

    def _pending_pair_partners(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        all_activities: Sequence[ScheduledActivity],
    ) -> list:
        """Parelles (tipus, bloc) d'aquest bloc que encara no estan col·locades."""
        placed_ids = {activity.teaching_block.id for activity in all_activities}
        return [
            (kind, partner)
            for kind, partner in self._partners_of(teaching_block, context)
            if partner.id not in placed_ids
        ]

    def _try_placed_consecutive_partner_slot(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        current_scheduled_activities: Sequence[ScheduledActivity],
        excluded_days: Optional[set],
    ) -> Optional[ScheduledActivity]:
        """Si la parella "Consecutiva amb" ja és col·locada, intenta posar
        aquest bloc just darrere (o just abans) al mateix dia."""
        required_slots = teaching_block.duration_blocks or 1
        placed = {activity.teaching_block.id: activity for activity in current_scheduled_activities}
        candidates = []
        for kind, partner in self._partners_of(teaching_block, context):
            if kind != "consecutive" or partner.id not in placed:
                continue
            anchor = placed[partner.id]
            if excluded_days and anchor.day in excluded_days:
                continue
            start = anchor.start_timeslot.period
            candidates.append(TimeSlot(day=anchor.day, period=start + anchor.duration))
            if start - required_slots >= 0:
                candidates.append(TimeSlot(day=anchor.day, period=start - required_slots))
        for skip_gap_check in (False, True):
            for slot in candidates:
                placement = self.place_at_slot(
                    teaching_block, context, current_scheduled_activities, slot,
                    skip_group_gap_check=skip_gap_check,
                )
                if placement is not None:
                    return placement
        return None

    def _try_joint_pair_slot(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        current_scheduled_activities: Sequence[ScheduledActivity],
        all_activities: Sequence[ScheduledActivity],
        required_slots: int,
        excluded_days: Optional[set],
        pending_partners: list,
    ) -> Optional[ScheduledActivity]:
        """Tria la millor franja per a aquest bloc entre les que deixen lloc
        a una de les seves parelles pendents (mateixa franja per a 1Q/2Q;
        just abans o just després per a les consecutives)."""
        best = None
        best_key = None
        for day in context.school_calendar.days:
            if excluded_days and day in excluded_days:
                continue
            for slot in context.school_calendar.periods_for_day(day):
                candidate = self.place_at_slot(
                    teaching_block, context, current_scheduled_activities, slot
                )
                if candidate is None:
                    continue
                trial = list(current_scheduled_activities) + [candidate]
                if not self._partner_fits_after(candidate, trial, context, pending_partners):
                    continue
                key = self._slot_preference_key(teaching_block, day, slot, all_activities, context)
                if best_key is None or key < best_key:
                    best_key, best = key, candidate
        return best

    def _partner_fits_after(
        self,
        candidate: ScheduledActivity,
        trial: Sequence[ScheduledActivity],
        context: GenerationContext,
        pending_partners: list,
    ) -> bool:
        day = candidate.day
        start = candidate.start_timeslot.period
        end = start + candidate.duration
        for kind, partner in pending_partners:
            partner_slots = (partner.duration_blocks or 1)
            if kind == "quarter":
                slots = [TimeSlot(day=day, period=start)]
            else:
                slots = [TimeSlot(day=day, period=end)]
                if start - partner_slots >= 0:
                    slots.append(TimeSlot(day=day, period=start - partner_slots))
            for slot in slots:
                if self.place_at_slot(
                    partner, context, trial, slot, skip_group_gap_check=True
                ) is not None:
                    return True
        return False

    def place_pair_partner(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        current_scheduled_activities: Sequence[ScheduledActivity],
        excluded_days: Optional[set] = None,
    ) -> Optional[ScheduledActivity]:
        """Col·loca `teaching_block` NOMÉS si pot enganxar-se a la seva
        parella ja col·locada (mateixa franja per a 1Q/2Q, just abans o
        després per a les consecutives). Retorna None si no és possible: en
        aquest cas el bloc es col·locarà normalment quan li toqui."""
        required_slots = teaching_block.duration_blocks or 1
        all_activities = (
            list(context.existing_scheduled_activities)
            + list(context.fixed_activities)
            + list(current_scheduled_activities)
        )
        snapped = self._try_quarter_pair_slot(
            teaching_block, context, all_activities, required_slots, excluded_days
        )
        if snapped is not None:
            return snapped
        return self._try_placed_consecutive_partner_slot(
            teaching_block, context, current_scheduled_activities, excluded_days
        )

    def _try_quarter_pair_slot(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        all_activities: Sequence[ScheduledActivity],
        required_slots: int,
        excluded_days: Optional[set],
    ) -> Optional[ScheduledActivity]:
        """Per defecte, compacta les parelles 1Q/2Q: si el grup pare d'aquest
        bloc ja té col·locada una activitat de l'altre quadrimestre, intenta
        primer aquella mateixa franja (dia + hora d'inici) abans de fer la
        cerca general. Si hi ha diverses franges candidates (perquè el grup
        pare ja té diverses activitats de l'altre quadrimestre en dies
        diferents), es prioritza la que coincideixi de professor amb la
        parella ja col·locada."""
        metadata = teaching_block.metadata or {}
        group_id = metadata.get("group_id") or metadata.get("group")
        candidate_subject = metadata.get("subject")
        if not group_id:
            return None

        candidate_parent, candidate_quarter = _parent_and_quarter(group_id, candidate_subject)
        if candidate_quarter is None:
            return None

        candidate_teacher_ids = set(teacher_names(teaching_block.preferred_teacher_id))

        candidates = []
        seen_slots = set()
        for activity in all_activities:
            existing_subject = (activity.teaching_block.metadata or {}).get("subject")
            activity_parent, activity_quarter = _parent_and_quarter(activity.group_id, existing_subject)
            if activity_quarter is None or activity_quarter == candidate_quarter:
                continue
            if self._is_synthetic_activity(activity):
                continue

            activity_teacher_ids = set(teacher_names(activity.teacher_id))
            teacher_matches = bool(candidate_teacher_ids) and not candidate_teacher_ids.isdisjoint(activity_teacher_ids)
            same_group = self._groups_overlap(activity_parent, candidate_parent)
            if not same_group and not teacher_matches:
                continue

            slot_key = (activity.day, activity.start_timeslot.period, same_group)
            if slot_key in seen_slots:
                continue
            seen_slots.add(slot_key)

            # Prioritat: mateix grup i mateix professor; mateix professor
            # encara que sigui d'un altre grup (el professor ve menys hores);
            # i, per últim, mateix grup amb un altre professor.
            if same_group and teacher_matches:
                priority = 0
            elif teacher_matches:
                priority = 1
            else:
                priority = 2
            candidates.append(
                (priority, activity.day, activity.start_timeslot.period, activity.start_timeslot, same_group)
            )

        candidates.sort(key=lambda item: (item[0], item[1], item[2]))

        for _, day, _period, slot, same_group in candidates:
            if excluded_days and day in excluded_days:
                continue
            if not same_group and not self._is_group_day_edge(
                group_id, day, slot, required_slots, all_activities
            ):
                # Una parella entre grups diferents només val si no deixa
                # aquesta classe sola enmig de l'horari del seu grup.
                continue
            if teaching_block.fixed_day and not teaching_block.fixed_start and self._day_name(day) != teaching_block.fixed_day.strip().lower():
                continue
            if self._is_blocked(slot, context.blocked_time_slots):
                continue
            if not self._fits_in_day(slot, required_slots, context.school_calendar.periods_per_day):
                continue
            if self._group_conflict_exists(teaching_block, slot, all_activities, context):
                continue
            if self._shared_group_day_edge_conflict_exists(
                teaching_block, slot, required_slots, all_activities
            ):
                continue
            if self._group_daily_gap_limit_conflict_exists(teaching_block, slot, all_activities, context):
                continue
            if self._teacher_conflict_exists(teaching_block, slot, all_activities):
                continue
            if self._group_time_window_conflict_exists(teaching_block, slot, context):
                continue
            if self._group_max_days_conflict_exists(teaching_block, slot, all_activities, context):
                continue
            if self._assignment_max_days_conflict_exists(teaching_block, slot, all_activities):
                continue
            if self._teacher_max_days_conflict_exists(teaching_block, slot, all_activities, context):
                continue
            if self._teacher_span_conflict_exists(teaching_block, slot, all_activities, context):
                continue
            if self._teacher_lunch_conflict_exists(teaching_block, slot, all_activities, context):
                continue
            if self._room_conflict_exists(teaching_block, slot, all_activities, context):
                continue

            return ScheduledActivity(
                teaching_block=teaching_block,
                day=day,
                start_timeslot=slot,
                duration=required_slots,
                room_id=teaching_block.preferred_room_id,
                teacher_id=teaching_block.preferred_teacher_id,
                group_id=group_id,
            )

        return None

    def place_at_slot(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        current_scheduled_activities: Sequence[ScheduledActivity],
        slot: TimeSlot,
        skip_group_gap_check: bool = False,
        all_activities: Optional[Sequence[ScheduledActivity]] = None,
        activities_by_day: Optional[dict[int, Sequence[ScheduledActivity]]] = None,
        group_activities_by_day: Optional[dict[int, Sequence[ScheduledActivity]]] = None,
        group_overlap_prechecked: bool = False,
        group_conflict_slots: Optional[set[tuple[int, int]]] = None,
        teacher_conflict_slots: Optional[set[tuple[int, int]]] = None,
        group_used_days: Optional[set[int]] = None,
        assignment_used_days: Optional[set[int]] = None,
    ) -> Optional[ScheduledActivity]:
        """Col·loca el bloc exactament en aquesta franja si compleix TOTES les
        mateixes restriccions que `place()`; si no, retorna None. Amb
        `skip_group_gap_check` s'omet la comprovació de forats del grup: es
        fa servir quan es mouen diverses classes alhora i el forat només
        existeix en estats intermedis; el resultat final es valida a part.
        Els índexs opcionals reutilitzen les mateixes activitats en cerques
        que proven moltes franges per a un únic estat."""
        required_slots = teaching_block.duration_blocks or 1
        if all_activities is None:
            existing_activities = list(context.existing_scheduled_activities) + list(context.fixed_activities)
            all_activities = list(existing_activities) + list(current_scheduled_activities)
        if activities_by_day is None:
            day_activities = [
                activity for activity in all_activities if activity.day == slot.day
            ]
        else:
            day_activities = activities_by_day.get(slot.day, ())
        if group_activities_by_day is not None:
            group_day_activities = group_activities_by_day.get(slot.day, ())
        else:
            group_day_activities = day_activities

        if teaching_block.fixed_day and not teaching_block.fixed_start and self._day_name(slot.day) != teaching_block.fixed_day.strip().lower():
            return None
        if self._is_blocked(slot, context.blocked_time_slots):
            return None
        if not self._fits_in_day(slot, required_slots, context.school_calendar.periods_per_day):
            return None
        if group_conflict_slots is None:
            if self._group_conflict_exists(
                teaching_block,
                slot,
                group_day_activities,
                context,
                group_overlap_prechecked=group_overlap_prechecked,
            ):
                return None
        elif (slot.day, slot.period) in group_conflict_slots:
            return None
        if not skip_group_gap_check and self._group_daily_gap_limit_conflict_exists(
            teaching_block, slot, day_activities, context
        ):
            return None
        if teacher_conflict_slots is None:
            if self._teacher_conflict_exists(teaching_block, slot, day_activities):
                return None
        elif (slot.day, slot.period) in teacher_conflict_slots:
            return None
        if self._group_time_window_conflict_exists(teaching_block, slot, context):
            return None
        if self._group_max_days_conflict_exists(
            teaching_block, slot, all_activities, context, used_days=group_used_days
        ):
            return None
        if self._assignment_max_days_conflict_exists(
            teaching_block, slot, all_activities, used_days=assignment_used_days
        ):
            return None
        if self._teacher_max_days_conflict_exists(teaching_block, slot, all_activities, context):
            return None
        if self._teacher_span_conflict_exists(teaching_block, slot, all_activities, context):
            return None
        if self._teacher_lunch_conflict_exists(teaching_block, slot, all_activities, context):
            return None
        if self._room_conflict_exists(teaching_block, slot, day_activities, context):
            return None
        metadata = teaching_block.metadata or {}
        return ScheduledActivity(
            teaching_block=teaching_block,
            day=slot.day,
            start_timeslot=slot,
            duration=required_slots,
            room_id=teaching_block.preferred_room_id,
            teacher_id=teaching_block.preferred_teacher_id,
            group_id=metadata.get("group_id") or metadata.get("group"),
        )

    def _is_group_day_edge(
        self,
        group_id: Optional[str],
        day: int,
        slot: TimeSlot,
        required_slots: int,
        all_activities: Sequence[ScheduledActivity],
    ) -> bool:
        """Cert si col·locar el bloc en aquesta franja el deixa a la primera o
        a l'última hora de l'horari del seu grup aquell dia (o si el grup no
        té cap altra classe aquell dia)."""
        target = {normalize_group_name(name) for name in group_names(group_id)}
        starts: List[int] = []
        ends: List[int] = []
        for activity in all_activities:
            if activity.day != day or self._is_synthetic_activity(activity):
                continue
            if not target & {normalize_group_name(name) for name in group_names(activity.group_id)}:
                continue
            starts.append(activity.start_timeslot.period)
            ends.append(activity.start_timeslot.period + activity.duration)
        if not starts:
            return True
        return slot.period <= min(starts) or slot.period + required_slots >= max(ends)

    def _day_name(self, day: int) -> str:
        if 0 <= day < len(self._DAY_NAMES_CA):
            return self._DAY_NAMES_CA[day]
        return f"el dia {day}"

    def explain_failure(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        current_scheduled_activities: Sequence[ScheduledActivity],
    ) -> List[str]:
        """Re-run the same slot scan as place(), but instead of stopping at
        the first valid slot, record every distinct constraint that rejected
        a candidate slot, so an incidence can explain all of its causes."""
        required_slots = teaching_block.duration_blocks or 1
        existing_activities = list(context.existing_scheduled_activities) + list(context.fixed_activities)
        all_activities = list(existing_activities) + list(current_scheduled_activities)

        metadata = teaching_block.metadata or {}
        teacher_name_label = metadata.get("teacher") or teacher_label(teaching_block.preferred_teacher_id) or "El professor"
        group_label = metadata.get("group") or metadata.get("group_id") or "El grup"
        room_label = teaching_block.preferred_room_id or metadata.get("room")

        reasons: List[str] = []
        seen: set = set()

        def add(reason: str) -> None:
            if reason not in seen:
                seen.add(reason)
                reasons.append(reason)

        any_calendar_slot = False

        for day in context.school_calendar.days:
            for slot in context.school_calendar.periods_for_day(day):
                if self._is_blocked(slot, context.blocked_time_slots):
                    continue

                if not self._fits_in_day(slot, required_slots, context.school_calendar.periods_per_day):
                    continue

                any_calendar_slot = True
                day_name = self._day_name(day)

                if self._group_same_subject_day_conflict_exists(teaching_block, day, slot, all_activities, context):
                    subject_label = metadata.get("subject") or teaching_block.id
                    add(f"L'assignatura {subject_label} ja està programada per al grup {group_label} {day_name}.")
                elif self._group_conflict_exists(teaching_block, slot, all_activities, context):
                    add(f"El grup {group_label} ja té una altra activitat {day_name} en aquesta franja.")

                if self._group_daily_gap_limit_conflict_exists(teaching_block, slot, all_activities, context):
                    add(f"El grup {group_label} no pot quedar amb més d'una franja lliure {day_name}.")

                if self._teacher_conflict_exists(teaching_block, slot, all_activities):
                    add(f"El professor {teacher_name_label} no està disponible {day_name}.")

                if self._group_time_window_conflict_exists(teaching_block, slot, context):
                    add(f"El grup {group_label} supera la franja horària permesa {day_name}.")

                if self._group_max_days_conflict_exists(teaching_block, slot, all_activities, context):
                    add(f"El grup {group_label} ja ha exhaurit el màxim de dies de classe permesos.")

                if self._assignment_max_days_conflict_exists(teaching_block, slot, all_activities):
                    add("L'assignatura ja ha exhaurit el màxim de dies per repartir-la.")

                if room_label and self._room_conflict_exists(teaching_block, slot, all_activities, context):
                    add(f"L'aula {room_label} està ocupada {day_name} en aquesta franja.")

        if not reasons:
            if not any_calendar_slot:
                add("No hi ha cap franja horària amb prou durada disponible per a aquesta activitat.")
            else:
                add("No s'ha trobat cap franja vàlida per col·locar aquesta activitat.")

        return reasons

    def _is_blocked(self, slot: TimeSlot, blocked_time_slots: Sequence[Tuple[int, int]]) -> bool:
        return (slot.day, slot.period) in blocked_time_slots

    def _fits_in_day(self, slot: TimeSlot, required_slots: int, periods_per_day: int) -> bool:
        return slot.period + required_slots <= periods_per_day

    def _teacher_conflict_exists(
        self,
        teaching_block: TeachingBlock,
        start_slot: TimeSlot,
        activities: Sequence[ScheduledActivity],
    ) -> bool:
        teacher_ids = teacher_names(teaching_block.preferred_teacher_id)
        if not teacher_ids:
            return False

        required_slots = teaching_block.duration_blocks or 1
        metadata = teaching_block.metadata or {}
        candidate_group = metadata.get("group_id") or metadata.get("group")
        candidate_subject = metadata.get("subject")
        candidate_quarter = quarter_suffix(candidate_subject) or quarter_suffix(candidate_group)

        for activity in activities:
            if activity.day != start_slot.day:
                continue
            activity_teacher_ids = teacher_names(activity.teacher_id)
            if not activity_teacher_ids or set(activity_teacher_ids).isdisjoint(teacher_ids):
                continue
            activity_end = activity.start_timeslot.period + activity.duration
            candidate_end = start_slot.period + required_slots
            if start_slot.period < activity_end and candidate_end > activity.start_timeslot.period:
                # Excepció: un professor pot fer una activitat de 1Q i una
                # altra de 2Q solapant-se en horari setmanal (sigui quina
                # sigui la durada exacta de cadascuna, p.ex. una assignatura
                # de 2h partida en dos blocs d'1h enfront d'una parella de 2h
                # en un sol bloc), ja que mai coincideixen en el temps real
                # (són trimestres/quadrimestres diferents dins el mateix
                # curs).
                if candidate_quarter is not None:
                    existing_subject = (activity.teaching_block.metadata or {}).get("subject")
                    existing_quarter = quarter_suffix(existing_subject) or quarter_suffix(activity.group_id)
                    if existing_quarter is not None and existing_quarter != candidate_quarter:
                        continue
                return True

        return False

    @staticmethod
    def _declared_consecutive_pair(
        teaching_block: TeachingBlock,
        other_subject: Optional[str],
        other_group: Optional[str],
        other_teacher: Optional[str],
        context: Optional[GenerationContext],
    ) -> bool:
        """Cert si el bloc i l'altra activitat són una parella declarada a la
        columna "Consecutiva amb" (p.ex. Projecte Integrat de la Cristina i
        de la Sònia a GI). Aquestes parelles han de poder caure el mateix
        dia i una darrere l'altra, així que queden eximides de la regla
        "una assignatura no es repeteix el mateix dia al grup"."""
        if context is None:
            return False
        pairs = (context.configuration or {}).get("consecutive_pairs") or []
        if not pairs:
            return False
        metadata = teaching_block.metadata or {}

        def key(subject, group, teacher):
            return (
                str(subject or "").strip().casefold(),
                str(group or "").strip().casefold(),
                str(teacher or "").strip().casefold(),
            )

        candidate = key(
            metadata.get("subject"),
            metadata.get("group_id") or metadata.get("group"),
            teaching_block.preferred_teacher_id or metadata.get("teacher"),
        )
        existing = key(other_subject, other_group, other_teacher)
        for pair in pairs:
            first, second = key(*pair["a"]), key(*pair["b"])
            if {first, second} == {candidate, existing} and first != second:
                return True
        return False

    def _group_conflict_exists(
        self,
        teaching_block: TeachingBlock,
        start_slot: TimeSlot,
        activities: Sequence[ScheduledActivity],
        context: Optional[GenerationContext] = None,
        group_overlap_prechecked: bool = False,
    ) -> bool:
        group_id = None
        if teaching_block.metadata:
            group_id = teaching_block.metadata.get("group_id") or teaching_block.metadata.get("group")
        if not group_id:
            return False

        required_slots = teaching_block.duration_blocks or 1
        candidate_subject = (teaching_block.metadata or {}).get("subject")
        candidate_subject_key = normalize_group_name(candidate_subject)
        candidate_parent, _ = _parent_and_quarter(group_id, candidate_subject)
        raw_split_groups = (context.configuration.get("split_groups") or set()) if context is not None else set()
        split_groups = {normalize_group_name(name) for name in raw_split_groups}
        group_is_split = candidate_parent in split_groups or normalize_group_name(group_id) in split_groups

        for activity in activities:
            if activity.day != start_slot.day:
                continue
            existing_subject = (activity.teaching_block.metadata or {}).get("subject")
            if not group_overlap_prechecked:
                activity_parent, _ = _parent_and_quarter(activity.group_id, existing_subject)
                if not self._groups_overlap(activity_parent, candidate_parent):
                    continue
            if candidate_subject_key and candidate_subject_key == normalize_group_name(existing_subject):
                if not self._declared_consecutive_pair(
                    teaching_block, existing_subject, activity.group_id, activity.teacher_id, context
                ):
                    if not is_support_pair(
                        context.configuration.get("support_pairs") or () if context else (),
                        (
                            str(candidate_subject or "").strip().casefold(),
                            str(group_id or "").strip().casefold(),
                            str(teaching_block.preferred_teacher_id or "").strip().casefold(),
                        ),
                        (
                            str(existing_subject or "").strip().casefold(),
                            str(activity.group_id or "").strip().casefold(),
                            str(activity.teacher_id or "").strip().casefold(),
                        ),
                    ):
                        return True
            activity_end = activity.start_timeslot.period + activity.duration
            candidate_end = start_slot.period + required_slots
            if start_slot.period < activity_end and candidate_end > activity.start_timeslot.period:
                # Exception 1: two activities of the same parent group are
                # allowed to overlap when one subject/group is 1Q and the
                # other 2Q, sigui quina sigui la seva durada exacta (p.ex.
                # una assignatura de 2h partida en dos blocs d'1h enfront
                # d'una parella de 2h en un sol bloc): mai coincideixen en
                # el temps real, són trimestres/quadrimestres diferents.
                if is_valid_quarter_pair(
                    group_id, candidate_subject, activity.group_id, existing_subject
                ):
                    continue
                if is_support_pair(
                    context.configuration.get("support_pairs") or (),
                    (
                        str(candidate_subject or "").strip().casefold(),
                        str(group_id or "").strip().casefold(),
                        str(teaching_block.preferred_teacher_id or "").strip().casefold(),
                    ),
                    (
                        str(existing_subject or "").strip().casefold(),
                        str(activity.group_id or "").strip().casefold(),
                        str(activity.teacher_id or "").strip().casefold(),
                    ),
                ):
                    continue

                # Exception 2: a group marked as "desdoblat" (split) can have
                # two simultaneous activities as long as the teacher and the
                # room are both different (each subgroup goes its own way).
                if group_is_split:
                    candidate_teacher_ids = teacher_names(teaching_block.preferred_teacher_id)
                    candidate_room = teaching_block.preferred_room_id
                    activity_teacher_ids = teacher_names(activity.teacher_id)
                    different_teacher = bool(candidate_teacher_ids) and bool(activity_teacher_ids) and set(candidate_teacher_ids).isdisjoint(activity_teacher_ids)
                    different_room = candidate_room and activity.room_id and candidate_room != activity.room_id
                    if different_teacher and different_room:
                        continue
                return True

        return False

    def _group_same_subject_day_conflict_exists(
        self,
        teaching_block: TeachingBlock,
        day: int,
        candidate_slot: Optional[TimeSlot],
        activities: Sequence[ScheduledActivity],
        context: Optional[GenerationContext] = None,
    ) -> bool:
        metadata = teaching_block.metadata or {}
        group_id = metadata.get("group_id") or metadata.get("group")
        subject_key = normalize_group_name(metadata.get("subject"))
        if not group_id or not subject_key:
            return False

        candidate_parent, _ = _parent_and_quarter(group_id, metadata.get("subject"))
        for activity in activities:
            if activity.day != day:
                continue
            existing_metadata = activity.teaching_block.metadata or {}
            existing_subject = existing_metadata.get("subject")
            if subject_key != normalize_group_name(existing_subject):
                continue
            existing_group = activity.group_id or existing_metadata.get("group_id") or existing_metadata.get("group")
            existing_parent, _ = _parent_and_quarter(existing_group, existing_subject)
            if self._groups_overlap(candidate_parent, existing_parent):
                if is_unconditionally_repeatable_subject(metadata.get("subject")):
                    continue
                if self._declared_consecutive_pair(
                    teaching_block, existing_subject, existing_group, activity.teacher_id, context
                ):
                    continue
                if self._same_day_split_allowed(
                    teaching_block, existing_subject, existing_group, activity.teacher_id, context
                ):
                    continue
                candidate_teachers = set(str(name).strip().casefold() for name in (
                    teaching_block.preferred_teacher_id or metadata.get("teacher") or ""
                ).split(",") if str(name).strip())
                existing_teachers = set(str(name).strip().casefold() for name in (
                    activity.teacher_id or ""
                ).split(",") if str(name).strip())
                if is_support_pair(
                    (context.configuration.get("support_pairs") or ()) if context else (),
                    (
                        str(metadata.get("subject") or "").strip().casefold(),
                        str(group_id or "").strip().casefold(),
                        str(teaching_block.preferred_teacher_id or metadata.get("teacher") or "").strip().casefold(),
                    ),
                    (
                        str(existing_subject or "").strip().casefold(),
                        str(existing_group or "").strip().casefold(),
                        str(activity.teacher_id or "").strip().casefold(),
                    ),
                ):
                    continue
                if candidate_teachers and existing_teachers and candidate_teachers.isdisjoint(existing_teachers):
                    continue
                hour_names = (
                    context.configuration.get("hour_names")
                    if context and context.configuration
                    else ()
                )
                candidate_start = (
                    hour_names[candidate_slot.period]
                    if candidate_slot is not None and 0 <= candidate_slot.period < len(hour_names)
                    else None
                )
                existing_start = (
                    hour_names[activity.start_timeslot.period]
                    if hasattr(activity, "start_timeslot")
                    and activity.start_timeslot is not None
                    and 0 <= activity.start_timeslot.period < len(hour_names)
                    else None
                )
                if group_break_between(
                    (context.configuration if context else None),
                    candidate_parent,
                    self._day_name(day),
                    candidate_start,
                    existing_start,
                ):
                    continue
                return True
        return False

    @staticmethod
    def _same_day_split_allowed(
        teaching_block: TeachingBlock,
        other_subject: Optional[str],
        other_group: Optional[str],
        other_teacher: Optional[str],
        context: Optional[GenerationContext],
    ) -> bool:
        """Cert si el bloc i l'altra activitat són sessions de la mateixa
        assignació amb \"Durades de sessió permeses\" de 2+ sessions."""
        if context is None:
            return False
        keys = split_allowed_keys(context.configuration)
        if not keys:
            return False
        metadata = teaching_block.metadata or {}

        def key(subject, group, teacher):
            return (
                str(subject or "").strip().casefold(),
                str(group or "").strip().casefold(),
                str(teacher or "").strip().casefold(),
            )

        candidate = key(
            metadata.get("subject"),
            metadata.get("group_id") or metadata.get("group"),
            teaching_block.preferred_teacher_id or metadata.get("teacher"),
        )
        return is_split_allowed(keys, candidate, key(other_subject, other_group, other_teacher))

    def _group_max_days_conflict_exists(
        self,
        teaching_block: TeachingBlock,
        start_slot: TimeSlot,
        activities: Sequence[ScheduledActivity],
        context: GenerationContext,
        used_days: Optional[set[int]] = None,
    ) -> bool:
        if teaching_block.fixed and teaching_block.fixed_day and teaching_block.fixed_start:
            return False

        group_id = None
        if teaching_block.metadata:
            group_id = teaching_block.metadata.get("group_id") or teaching_block.metadata.get("group")
        if not group_id:
            return False

        max_days = get_group_max_days(group_id, context.configuration.get("group_max_days_constraints"))
        if max_days is None:
            return False

        candidate_subject = (teaching_block.metadata or {}).get("subject")
        candidate_parent, _ = _parent_and_quarter(group_id, candidate_subject)

        if used_days is None:
            used_days = set()
            for activity in activities:
                if self._is_synthetic_activity(activity):
                    continue
                existing_subject = (activity.teaching_block.metadata or {}).get("subject")
                activity_parent, _ = _parent_and_quarter(activity.group_id, existing_subject)
                if not self._groups_overlap(activity_parent, candidate_parent):
                    continue
                used_days.add(activity.day)

        if start_slot.day in used_days:
            return False

        return len(used_days) >= max_days

    def _teacher_span_info(
        self,
        teaching_block: TeachingBlock,
        day: int,
        start_period: int,
        activities: Sequence[ScheduledActivity],
        context: GenerationContext,
    ) -> tuple:
        """(excés_tou, excés_dur, segon_dia_llarg) d'amplada del dia del professor
        si s'hi col·loca el bloc. Excés tou: franges per sobre de l'amplada
        habitual (jornada completa). Excés dur: franges per sobre del màxim
        absolut (mai es pot superar). Segon dia llarg: el bloc faria un segon dia
        de la setmana per sobre de l'amplada habitual."""
        soft_constraints = context.configuration.get("teacher_max_span_constraints") or {}
        hard_slots = context.configuration.get("teacher_hard_span_slots")
        if not soft_constraints and not hard_slots:
            return 0, 0, False
        teacher_id = (teaching_block.metadata or {}).get("teacher") or teaching_block.preferred_teacher_id
        duration = max(int(teaching_block.duration_blocks or 1), 1)
        soft_worst = hard_worst = 0
        second_long = False
        for teacher_name in teacher_names(teacher_id):
            key = teacher_name.casefold()
            max_span = get_teacher_max_span(teacher_name, soft_constraints)
            per_day: dict = {}
            for activity in activities:
                if self._is_synthetic_activity(activity):
                    continue
                if key not in {name.casefold() for name in teacher_names(activity.teacher_id)}:
                    continue
                first = activity.start_timeslot.period
                bounds = per_day.setdefault(activity.day, [first, first])
                bounds[0] = min(bounds[0], first)
                bounds[1] = max(bounds[1], first + max(int(activity.duration or 1), 1))
            low, high = start_period, start_period + duration
            if day in per_day:
                low, high = min(low, per_day[day][0]), max(high, per_day[day][1])
            span = high - low
            if hard_slots:
                hard_worst = max(hard_worst, span - int(hard_slots))
            if max_span is not None:
                soft_worst = max(soft_worst, span - max_span)
                allowed_long = int(context.configuration.get("teacher_max_long_days") or 1)
                other_long = sum(
                    1 for other, bounds in per_day.items() if other != day and bounds[1] - bounds[0] > max_span
                )
                if span > max_span and other_long >= allowed_long:
                    second_long = True
        return max(soft_worst, 0), max(hard_worst, 0), second_long

    def _teacher_span_excess(
        self,
        teaching_block: TeachingBlock,
        day: int,
        start_period: int,
        activities: Sequence[ScheduledActivity],
        context: GenerationContext,
    ) -> int:
        return self._teacher_span_info(teaching_block, day, start_period, activities, context)[0]

    def _teacher_lunch_conflict_exists(self, teaching_block, start_slot, activities, context) -> bool:
        config = context.configuration or {}
        day_names, hour_names = config.get("day_names") or [], config.get("hour_names") or []
        metadata = teaching_block.metadata or {}
        if (
            config.get("_lunch_relaxed_now") or teaching_block.fixed
            or start_slot.day >= len(day_names) or not hour_names
        ):
            return False

        def entry(meta, group, start, length):
            quarter = _parent_and_quarter(group, meta.get("subject"))[1]
            groups = {name.casefold() for name in group_names(group)}
            return groups, quarter if quarter in ("1q", "2q") else None, start, start + length

        new = entry(
            metadata, metadata.get("group_id") or metadata.get("group"),
            start_slot.period, teaching_block.duration_blocks or 1,
        )
        teachers = teacher_names(metadata.get("teacher") or teaching_block.preferred_teacher_id)
        for teacher in teachers:
            classes = [new]
            for activity in activities:
                meta = activity.teaching_block.metadata or {}
                if (
                    activity.day != start_slot.day or self._is_synthetic_activity(activity)
                    or teacher.casefold() not in {n.casefold() for n in teacher_names(activity.teacher_id)}
                ):
                    continue
                classes.append(entry(
                    meta, activity.group_id or meta.get("group_id") or meta.get("group"),
                    activity.start_timeslot.period, activity.duration,
                ))
            if lunch_broken(classes, day_names[start_slot.day], hour_names):
                return True
        return False

    def _teacher_span_conflict_exists(
        self,
        teaching_block: TeachingBlock,
        start_slot: TimeSlot,
        activities: Sequence[ScheduledActivity],
        context: GenerationContext,
    ) -> bool:
        """Amplada del dia del professor. Màxim absolut (11 h): mai es pot superar.
        Amplada habitual (9 h): es pot superar només un dia a la setmana, i a la
        passada de relaxació."""
        if teaching_block.fixed and teaching_block.fixed_day and teaching_block.fixed_start:
            return False
        soft_excess, hard_excess, second_long = self._teacher_span_info(
            teaching_block, start_slot.day, start_slot.period, activities, context
        )
        if hard_excess > 0:
            return True
        if context.configuration.get("_attendance_relaxed_now") or context.configuration.get("_span_relaxed_now"):
            return second_long
        return soft_excess > 0

    def _teacher_max_days_conflict_exists(
        self,
        teaching_block: TeachingBlock,
        start_slot: TimeSlot,
        activities: Sequence[ScheduledActivity],
        context: GenerationContext,
    ) -> bool:
        if teaching_block.fixed and teaching_block.fixed_day and teaching_block.fixed_start:
            return False

        teacher_id = (teaching_block.metadata or {}).get("teacher") or teaching_block.preferred_teacher_id
        teacher_ids = teacher_names(teacher_id)
        if not teacher_ids:
            return False

        constraints = context.configuration.get("teacher_max_days_constraints")
        for teacher_name in teacher_ids:
            max_days = get_teacher_max_days(teacher_name, constraints)
            if max_days is None:
                continue

            used_days = {
                activity.day
                for activity in activities
                if not self._is_synthetic_activity(activity)
                and not is_non_class_subject((activity.teaching_block.metadata or {}).get("subject"))
                and teacher_name.casefold() in {
                    name.casefold() for name in teacher_names(activity.teacher_id)
                }
            }
            if start_slot.day not in used_days and len(used_days) >= max_days:
                return True

        # Màxim de dies d'assistència: límit estricte que compta qualsevol
        # activitat del professor (classe, tutoria, coordinació, reunions,
        # hores de centre), no només les classes.
        if context.configuration.get("_attendance_relaxed_now"):
            return False
        attendance_constraints = context.configuration.get("teacher_max_attendance_days_constraints")
        for teacher_name in teacher_ids:
            max_attendance = get_teacher_max_attendance_days(teacher_name, attendance_constraints)
            if max_attendance is None:
                continue

            attendance_days = {
                activity.day
                for activity in activities
                if not self._is_synthetic_activity(activity)
                and teacher_name.casefold() in {
                    name.casefold() for name in teacher_names(activity.teacher_id)
                }
            }
            if start_slot.day not in attendance_days and len(attendance_days) >= max_attendance:
                return True

        return False

    def _assignment_max_days_conflict_exists(
        self,
        teaching_block: TeachingBlock,
        start_slot: TimeSlot,
        activities: Sequence[ScheduledActivity],
        used_days: Optional[set[int]] = None,
    ) -> bool:
        metadata = teaching_block.metadata or {}
        requirement_id = metadata.get("requirement_id")
        max_days = metadata.get("max_distribution_days")
        if not requirement_id or max_days in (None, ""):
            return False

        try:
            max_days = int(max_days)
        except (TypeError, ValueError):
            return False
        if max_days < 1:
            return False

        if used_days is None:
            used_days = {
                activity.day
                for activity in activities
                if (activity.teaching_block.metadata or {}).get("requirement_id") == requirement_id
            }
        return start_slot.day not in used_days and len(used_days) >= max_days

    def _group_time_window_conflict_exists(
        self,
        teaching_block: TeachingBlock,
        start_slot: TimeSlot,
        context: GenerationContext,
    ) -> bool:
        if teaching_block.fixed and teaching_block.fixed_day and teaching_block.fixed_start:
            return False

        group_id = None
        if teaching_block.metadata:
            group_id = teaching_block.metadata.get("group_id") or teaching_block.metadata.get("group")
        if not group_id:
            return False

        window = get_group_time_window(
            group_id, context.configuration.get("group_time_window_constraints"), day=self._day_name(start_slot.day)
        )
        if window is None:
            return False

        required_slots = teaching_block.duration_blocks or 1
        if self._uses_period_index_window(window, context.school_calendar.periods_per_day):
            for offset in range(required_slots):
                slot_period = start_slot.period + offset
                if slot_period >= context.school_calendar.periods_per_day:
                    return True
                if not self._is_within_window(slot_period, window):
                    return True
            return False

        hour_names = context.configuration.get("hour_names") or []
        period_length = context.school_calendar.period_length_minutes
        for offset in range(required_slots):
            slot_period = start_slot.period + offset
            if slot_period >= context.school_calendar.periods_per_day:
                return True

            slot_time = None
            if hour_names:
                if slot_period < len(hour_names):
                    slot_time = hour_names[slot_period]
            if slot_time is None:
                slot_time = (slot_period * period_length) + context.school_calendar.period_length_minutes

            slot_minutes = self._parse_minutes(slot_time)
            if slot_minutes is None:
                continue
            if not self._is_within_window(slot_minutes, window):
                return True

        return False

    def _uses_period_index_window(self, window: Tuple[int, int], periods_per_day: int) -> bool:
        start, end = window
        return all(isinstance(value, int) and 0 <= value < periods_per_day for value in (start, end))

    def _parse_minutes(self, value) -> Optional[int]:
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            token = value.strip()
            if not token:
                return None
            if re.fullmatch(r"\d+", token):
                return int(token)
            if ":" in token:
                hour_text, minute_text = token.split(":", 1)
                try:
                    hour = int(hour_text)
                    minute = int(minute_text)
                except ValueError:
                    return None
                return hour * 60 + minute
        return None

    def _is_within_window(self, slot_minutes: int, window: Tuple[int, int]) -> bool:
        start_minutes, end_minutes = window
        if start_minutes > end_minutes:
            start_minutes, end_minutes = end_minutes, start_minutes
        return start_minutes <= slot_minutes <= end_minutes

    def _room_conflict_exists(
        self,
        teaching_block: TeachingBlock,
        start_slot: TimeSlot,
        activities: Sequence[ScheduledActivity],
        context: GenerationContext,
    ) -> bool:
        if not context.configuration.get("room_constraints_enabled", False):
            return False

        room_id = teaching_block.preferred_room_id
        if not room_id:
            return False

        required_slots = teaching_block.duration_blocks or 1
        metadata = teaching_block.metadata or {}
        candidate_group = metadata.get("group_id") or metadata.get("group")
        candidate_subject = metadata.get("subject")
        candidate_quarter = quarter_suffix(candidate_subject) or quarter_suffix(candidate_group)

        for activity in activities:
            if activity.day != start_slot.day:
                continue
            if activity.room_id != room_id:
                continue
            activity_end = activity.start_timeslot.period + activity.duration
            candidate_end = start_slot.period + required_slots
            if start_slot.period < activity_end and candidate_end > activity.start_timeslot.period:
                # Excepció: dues activitats poden compartir aula i franja si
                # una és 1Q i l'altra 2Q, ja que mai coincideixen en el temps
                # real (són trimestres/quadrimestres diferents).
                if candidate_quarter is not None:
                    existing_subject = (activity.teaching_block.metadata or {}).get("subject")
                    existing_quarter = quarter_suffix(existing_subject) or quarter_suffix(activity.group_id)
                    if existing_quarter is not None and existing_quarter != candidate_quarter:
                        continue
                return True

        return False

