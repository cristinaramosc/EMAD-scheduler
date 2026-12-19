from __future__ import annotations

import hashlib
import random
import time
import zlib
from typing import List, Optional, Sequence, Union

try:
    from backend.models.teaching_block import TeachingBlock
    from backend.models.teaching_requirement import TeachingRequirement
    from backend.services.block_generator import BlockGenerator
except ModuleNotFoundError:  # pragma: no cover
    from models.teaching_block import TeachingBlock
    from models.teaching_requirement import TeachingRequirement
    from services.block_generator import BlockGenerator
from .models import Activity, Conflict, GenerationContext, GenerationResult, ScheduleProposal, ScheduledActivity, TimeSlot
from .placement_strategy import GreedyPlacementStrategy, PlacementStrategy
from .preference_policy import SchedulePreferencePolicy
from .shared_group_rules import is_shared_gi_gp_day_edge, is_shared_gi_gp_group
from .quarter_utils import group_names, is_valid_quarter_pair, normalize_group_name, parent_and_quarter, parent_and_quarter as _parent_and_quarter, quarter_suffix
from .constraints.group_same_subject_day import group_break_between
from .solver_repair import solve_requirements, solver_available
from .subject_utils import is_non_class_subject, is_non_lective_tutoria
from .teacher_utils import teacher_label, teacher_names
from .proposal_scorer import ProposalScorer


class SchedulerGenerator:
    """Deterministic scheduler with a bounded fallback search."""

    _BACKTRACKING_MAX_STATES = 5000
    # Temps total (segons) que poden gastar, entre totes, les cerques amb
    # backtracking d'una generació. Quan s'esgota, es deixa de reintentar.
    _BACKTRACKING_TIME_BUDGET_S = 5.0
    # Temps màxim (segons) del solver exacte que intenta col·locar els blocs
    # que el voraç no ha pogut col·locar. Sense `ortools` no es fa res.
    _SOLVER_REPAIR_TIME_LIMIT_S = 30.0

    def __init__(self, placement_strategy: Optional[PlacementStrategy] = None, scorer: Optional[ProposalScorer] = None) -> None:
        self._placement_strategy = placement_strategy or GreedyPlacementStrategy()
        self._scorer = scorer or ProposalScorer()

    def generate(
        self,
        teaching_blocks: Union[List[TeachingBlock], List[TeachingRequirement]],
        context: GenerationContext,
        max_proposals: int = 10,
    ) -> GenerationResult:
        started_at = time.perf_counter()
        proposals: List[ScheduleProposal] = []
        warnings: List[dict] = []
        generated_scheduled_activities: List[ScheduledActivity] = []

        requirements_input = None
        if teaching_blocks and isinstance(teaching_blocks[0], TeachingRequirement):
            requirements_input = self._prioritize_consecutive_requirements(
                teaching_blocks, context
            )
            context.configuration["use_preferred_days"] = True
            teaching_blocks = self._build_blocks_from_requirements(requirements_input, context)

        total_blocks = len(teaching_blocks)

        if total_blocks == 0:
            proposal = self._build_proposal([], [], "empty")
            return GenerationResult(
                generated_scheduled_activities=[],
                warnings=[],
                statistics={"blocks_total": 0, "blocks_placed": 0, "blocks_failed": 0, "proposals_generated": 1},
                elapsed_time_ms=0.0,
                proposals=[proposal],
                valid=True,
                schedule_proposal=proposal,
            )

        # Parelles de blocs que han d'anar junts (consecutives declarades i
        # 1Q/2Q del mateix professor): el col·locador les fa servir per
        # triar, per a la primera peça, una franja on la segona també hi càpiga.
        context.configuration["pair_partners"] = self._build_pair_partners(teaching_blocks, context)
        self._consecutive_block_ids = self._consecutive_ids(context.configuration["pair_partners"])

        orderings = self._build_orderings(teaching_blocks, context)
        backtracking_deadline = time.perf_counter() + self._BACKTRACKING_TIME_BUDGET_S
        # El voraç és determinista: el resultat de la 1a ronda es reaprofita
        # a la 2a en lloc de tornar-lo a calcular.
        greedy_cache: dict = {}

        def run(
            ordering,
            use_preferred_days: bool,
            allow_backtracking: bool = False,
        ) -> Optional[int]:
            nonlocal generated_scheduled_activities
            context.configuration["use_preferred_days"] = use_preferred_days
            cache_key = (id(ordering), use_preferred_days)
            if cache_key in greedy_cache:
                cached_activities, cached_warnings = greedy_cache[cache_key]
                scheduled_activities, placement_warnings = list(cached_activities), list(cached_warnings)
            else:
                scheduled_activities, placement_warnings = self._generate_for_ordering(ordering, context)
                greedy_cache[cache_key] = (list(scheduled_activities), list(placement_warnings))
            backtracking_used = False
            initial_metrics = self._preference_metrics(scheduled_activities, context)
            current_rank = self._activity_preference_rank(
                initial_metrics,
                unplaced_activities=len(placement_warnings),
                ignores_preferred_days=not use_preferred_days,
            )
            needs_preference_search = any(
                initial_metrics[key] > 0
                for key in (
                    "unjoined_consecutive_count",
                    "shared_group_not_edge_count",
                    "preferred_day_misses",
                )
            )
            if (
                allow_backtracking
                and (placement_warnings or needs_preference_search)
                and time.perf_counter() < backtracking_deadline
            ):
                self._backtracking_deadline = backtracking_deadline
                searched_activities = self._bounded_backtracking_search(ordering, context)
                if searched_activities is not None:
                    searched_metrics = self._preference_metrics(searched_activities, context)
                    searched_rank = self._activity_preference_rank(
                        searched_metrics,
                        unplaced_activities=0,
                        ignores_preferred_days=not use_preferred_days,
                    )
                    if searched_rank < current_rank:
                        scheduled_activities = searched_activities
                        placement_warnings = []
                        backtracking_used = True
            scheduled_activities = self._repair_group_gaps(scheduled_activities, context)
            scheduled_activities = self._balance_group_days(scheduled_activities, context)
            scheduled_activities = self._arrange_quarter_activities(scheduled_activities, context)
            scheduled_activities = self._align_quarter_pair_starts(scheduled_activities, context)
            scheduled_activities = self._arrange_consecutive_pairs(scheduled_activities, context)
            scheduled_activities = self._arrange_support_activities(scheduled_activities, context)
            scheduled_activities = self._repair_group_gaps(scheduled_activities, context)
            scheduled_activities = self._arrange_shared_group_day_edges(scheduled_activities, context)
            if not scheduled_activities and placement_warnings:
                # Totes les passades fallen sobre els mateixos blocs: es
                # substitueix en lloc d'afegir, o les incidències es dupliquen.
                warnings[:] = list(placement_warnings)
                return None

            proposal = self._build_proposal(scheduled_activities, placement_warnings, "phase-1", context)
            proposal.conflicts = self._detect_conflicts(proposal)
            breakdown = self._scorer.calculate(proposal, context)
            proposal.score = breakdown.total_score
            proposal.score_breakdown = breakdown
            preference_metrics = self._preference_metrics(scheduled_activities, context)
            proposal.metadata = {
                **(proposal.metadata or {}),
                "score_breakdown": breakdown,
                "ignores_preferred_days": not use_preferred_days,
                **preference_metrics,
                "bounded_backtracking": backtracking_used,
            }
            proposals.append(proposal)
            if (
                scheduled_activities
                and (
                    not generated_scheduled_activities
                    or backtracking_used
                )
            ):
                generated_scheduled_activities = list(scheduled_activities)
            return len(proposal.warnings)

        primary_warnings: dict = {}
        for position, ordering in enumerate(orderings[:max_proposals]):
            result = run(ordering, True)
            primary_warnings[position] = 10 ** 6 if result is None else result

        def most_promising(candidates: List[List[TeachingBlock]], how_many: int) -> List[List[TeachingBlock]]:
            """Els reintents comencen pels ordres que millor han anat a la primera ronda."""
            ranked = sorted(range(min(len(candidates), len(primary_warnings))), key=lambda i: (primary_warnings[i], i))
            return [candidates[i] for i in ranked[:how_many]]

        if not proposals or any(
            item.warnings
            or (item.metadata or {}).get("unjoined_consecutive_count", 0) > 0
            for item in proposals
        ):
            for ordering in most_promising(orderings[:max_proposals], 3):
                run(ordering, True, allow_backtracking=True)

        # Les preferències de dia no poden deixar una classe sense ubicar: si la millor
        # proposta amb preferències té avisos, es generen també propostes sense.
        has_preferences = any((block.metadata or {}).get("preferred_days") for block in teaching_blocks)
        if has_preferences and (not proposals or min(len(item.warnings) for item in proposals) > 0):
            # També els blocs es reconstrueixen sense preferència: la distribució de cada
            # assignatura en sessions es tria amb una col·locació provisional que ja la feia servir.
            context.configuration["use_preferred_days"] = False
            fallback_blocks = (
                self._build_blocks_from_requirements(requirements_input, context)
                if requirements_input is not None
                else teaching_blocks
            )
            context.configuration["pair_partners"] = self._build_pair_partners(fallback_blocks, context)
            self._consecutive_block_ids = self._consecutive_ids(context.configuration["pair_partners"])
            for ordering in most_promising(self._build_orderings(fallback_blocks, context), 3):
                run(ordering, False, allow_backtracking=True)
        context.configuration["use_preferred_days"] = True

        # Si la millor proposta del voraç deixa blocs sense col·locar, es
        # prova de resoldre el problema sencer amb un solver exacte. La
        # proposta resultant entra al rànquing com qualsevol altra.
        repaired: Optional[ScheduleProposal] = None
        if requirements_input is not None and (
            not proposals
            or min(len(p.warnings) for p in proposals) > 0
            or min(self._group_gap_violations(p, context) for p in proposals) > 0
        ):
            repaired = self._try_solver_repair(requirements_input, context, proposals)
            if repaired is not None:
                proposals.append(repaired)

        # Últim recurs: si encara hi ha blocs sense col·locar, es repeteix la
        # generació podent (1) repartir assignatures en més dies que el màxim
        # (parts d'1,5 h o més) i (2) cedir el màxim de dies d'assistència d'un
        # professor. Primer es prova sempre amb tots els límits; cada cessió
        # queda anotada a `relaxations` perquè es validi.
        complete = any(not item.warnings for item in proposals) or (repaired is not None and not repaired.warnings)
        if requirements_input is not None and not complete and context.configuration.get("enable_relaxation", False):
            context.configuration["relax_attendance_days"] = True
            context.configuration["relax_distribution_days"] = True
            try:
                context.configuration["use_preferred_days"] = False
                relaxed_blocks = self._build_blocks_from_requirements(requirements_input, context)
                context.configuration["pair_partners"] = self._build_pair_partners(relaxed_blocks, context)
                self._consecutive_block_ids = self._consecutive_ids(context.configuration["pair_partners"])
                before = len(proposals)
                for ordering in most_promising(self._build_orderings(relaxed_blocks, context), 3):
                    run(ordering, False, allow_backtracking=True)
                # Solver exacte amb la relaxació, només per als requeriments
                # que continuen sense col·locar.
                if min(len(item.warnings) for item in proposals) > 0:
                    best_now = min(proposals, key=lambda item: len(item.warnings))
                    missing = {
                        (str(w.get("subject")), str(w.get("group")), str(w.get("teacher")))
                        for w in best_now.warnings
                        if isinstance(w, dict)
                    }
                    context.configuration["relax_requirement_ids"] = {
                        r.id
                        for r in requirements_input
                        if (str(r.subject_id), str(r.group_id), teacher_label(r.teacher_id)) in missing
                    }
                    relaxed_repair = self._try_solver_repair(requirements_input, context, proposals)
                    if relaxed_repair is not None:
                        proposals.append(relaxed_repair)
                        if not relaxed_repair.warnings:
                            repaired = relaxed_repair
                for item in proposals[before:]:
                    item.metadata = {
                        **(item.metadata or {}),
                        "relaxed": True,
                        "relaxations": self._relaxations_for(item, context),
                    }
            finally:
                context.configuration["relax_attendance_days"] = False
                context.configuration["relax_distribution_days"] = False
                context.configuration["relax_requirement_ids"] = set()
                context.configuration["use_preferred_days"] = True

        proposals.sort(
            key=lambda proposal: SchedulePreferencePolicy.ranking_key(
                hard_conflicts=len(proposal.conflicts),
                unplaced_activities=len(proposal.warnings),
                unjoined_consecutive_pairs=(proposal.metadata or {}).get("unjoined_consecutive_count", 0),
                shared_group_not_edge=(proposal.metadata or {}).get("shared_group_not_edge_count", 0),
                preferred_day_misses=(proposal.metadata or {}).get("preferred_day_misses", 0),
                ignores_preferred_days=(proposal.metadata or {}).get("ignores_preferred_days", False),
                quality_score=proposal.score,
            )
        )
        # Una proposta completa del solver passa al davant: el rànquing del
        # generador compta conflictes amb un detector bàsic i podria deixar
        # per davant una proposta amb blocs sense col·locar.
        if repaired is not None and not repaired.warnings:
            if proposals[0] is not repaired:
                proposals.remove(repaired)
                proposals.insert(0, repaired)
            generated_scheduled_activities = list((repaired.metadata or {}).get("scheduled_activities", []))
        del proposals[max_proposals + 2:]
        result_warnings = proposals[0].warnings if proposals else warnings
        elapsed_ms = round((time.perf_counter() - started_at) * 1000, 3)
        valid = len(proposals) > 0

        return GenerationResult(
            generated_scheduled_activities=generated_scheduled_activities,
            warnings=result_warnings,
            statistics={
                "blocks_total": total_blocks,
                "blocks_placed": len(proposals[0].activities) if proposals else 0,
                "blocks_failed": len(result_warnings),
                "proposals_generated": len(proposals),
            },
            elapsed_time_ms=elapsed_ms,
            proposals=proposals,
            valid=valid,
            schedule_proposal=proposals[0] if proposals else None,
        )

    @staticmethod
    def _prioritize_consecutive_requirements(
        requirements: Sequence[TeachingRequirement],
        context: GenerationContext,
    ) -> List[TeachingRequirement]:
        """Build the linked assignments' distributions before unrelated ones."""
        consecutive_keys = set()
        for pair in (context.configuration or {}).get("consecutive_pairs") or []:
            for side in ("a", "b"):
                key = pair.get(side)
                if key:
                    subject, group, teacher = key
                    consecutive_keys.add(
                        (
                            str(subject or "").strip().casefold(),
                            str(group or "").strip().casefold(),
                            ", ".join(name.casefold() for name in teacher_names(teacher)),
                        )
                    )

        def sort_key(requirement: TeachingRequirement) -> tuple:
            key = (
                str(requirement.subject_id or "").strip().casefold(),
                str(requirement.group_id or "").strip().casefold(),
                ", ".join(name.casefold() for name in teacher_names(requirement.teacher_id)),
            )
            return (
                0 if key in consecutive_keys else 1,
                0 if requirement.preferred_rooms else 1,  # amb aula assignada (Taller) primer
                requirement.priority,
            )

        return sorted(requirements, key=sort_key)

    def _order_distributions_by_preference(self, distributions: Sequence[List]) -> List[List]:
        """Ordena les distribucions possibles evitant concentrar totes les
        hores en un únic bloc quan hi ha flexibilitat de dies: prioritza
        primer les distribucions amb més d'un bloc, després les més
        equilibrades (menys diferència entre el bloc més gran i el més
        petit), i deixa el bloc únic com a últim recurs."""

        def sort_key(distribution):
            sizes = [block.duration_blocks for block in distribution]
            is_single_block = 1 if len(sizes) == 1 else 0
            spread = max(sizes) - min(sizes) if len(sizes) > 1 else 0
            return (is_single_block, spread, len(sizes))

        return sorted(distributions, key=sort_key)

    @staticmethod
    def _extended_distributions(requirement: TeachingRequirement, block_generator: BlockGenerator, more_days: bool = True) -> List[List]:
        """Distribucions fora de la norma, només com a últim recurs: més dies
        que el màxim declarat i/o parts d'1 h (per sota de les d'1,5 h)."""
        from dataclasses import replace

        base = {
            tuple(block.duration_blocks for block in distribution)
            for distribution in block_generator.generate(requirement)
        }
        max_days = int(requirement.max_distribution_days or 1)
        widest = max(max_days, requirement.weekly_blocks // 2) if more_days else max_days
        wider = replace(requirement, max_distribution_days=widest, max_days=widest)
        return [
            distribution
            for distribution in block_generator.generate(wider, min_part_blocks=2)
            if tuple(block.duration_blocks for block in distribution) not in base
        ]

    def _relaxations_for(self, proposal: ScheduleProposal, context: GenerationContext) -> List[dict]:
        """Límits que una proposta ha hagut de cedir: s'informen com a avisos."""
        activities = (proposal.metadata or {}).get("scheduled_activities") or []
        found: List[dict] = []
        limits = context.configuration.get("teacher_max_attendance_days_constraints") or {}
        days_by_teacher: dict = {}
        for activity in list(context.existing_scheduled_activities) + list(context.fixed_activities) + list(activities):
            if (activity.metadata or {}).get("synthetic") or (activity.teaching_block.metadata or {}).get("synthetic"):
                continue
            for teacher in teacher_names(activity.teacher_id):
                days_by_teacher.setdefault(teacher.casefold(), set()).add(activity.day)
        for teacher, limit in limits.items():
            used = days_by_teacher.get(str(teacher).casefold(), set())
            if int(limit) > 0 and len(used) > int(limit):
                found.append({"type": "teacher_max_attendance_days", "teacher": teacher, "limit": int(limit), "days": len(used)})
        totals: dict = {}
        for activity in activities:
            rid = (activity.teaching_block.metadata or {}).get("requirement_id")
            if rid is not None:
                totals[rid] = totals.get(rid, 0) + (activity.duration or 0)
        for activity in activities:
            meta = activity.teaching_block.metadata or {}
            rid = meta.get("requirement_id")
            explicit = meta.get("allowed_session_lengths")
            if rid is not None and not explicit and (activity.duration or 0) < 3 <= totals.get(rid, 0):
                found.append({
                    "type": "session_length",
                    "subject": meta.get("subject"),
                    "group": meta.get("group"),
                    "duration_hours": (activity.duration or 0) / 2,
                    "minimum_hours": 1.5,
                })
        by_requirement: dict = {}
        for activity in activities:
            meta = activity.teaching_block.metadata or {}
            if meta.get("requirement_id") is not None and meta.get("max_distribution_days"):
                entry = by_requirement.setdefault(meta["requirement_id"], [meta, set()])
                entry[1].add(activity.day)
        for meta, used in by_requirement.values():
            if len(used) > int(meta["max_distribution_days"]):
                found.append({
                    "type": "distribution_days",
                    "subject": meta.get("subject"),
                    "group": meta.get("group"),
                    "limit": int(meta["max_distribution_days"]),
                    "days": len(used),
                })
        return found

    def _widest_balanced_distribution(self, distributions: Sequence[List]) -> List:
        """Tria la distribució que fa servir MÉS dies (el màxim permès per la
        restricció "Màx. dies per repartir") i, entre aquestes, la més
        equilibrada — per tant, amb les sessions més curtes.

        S'usa només com a últim recurs, quan cap distribució no s'ha pogut
        col·locar sencera: amb sessions petites hi ha moltes més
        possibilitats de col·locar-les que amb un bloc únic gegant.
        """

        def sizes(distribution):
            return [block.duration_blocks for block in distribution]

        widest = max(len(distribution) for distribution in distributions)
        candidates = [distribution for distribution in distributions if len(distribution) == widest]
        return min(candidates, key=lambda distribution: (max(sizes(distribution)) - min(sizes(distribution)), sizes(distribution)))

    def _build_blocks_from_requirements(
        self, requirements: Sequence[TeachingRequirement], context: Optional[GenerationContext] = None
    ) -> List[TeachingBlock]:
        block_generator = BlockGenerator()
        blocks: List[TeachingBlock] = []
        # Activitats ja "compromeses" per requeriments anteriors d'aquesta
        # mateixa crida, per poder comprovar si una distribució concreta
        # realment té lloc a l'horari abans de triar-la.
        tentative_scheduled: List[ScheduledActivity] = []

        for requirement in requirements:
            distributions = block_generator.generate(requirement)
            if not distributions:
                continue

            metadata = {
                "requirement_id": requirement.id,
                "max_distribution_days": requirement.max_distribution_days,
                "preferred_days": requirement.preferred_days,
                "priority": requirement.priority,
                "group_id": requirement.group_id,
                "subject_id": requirement.subject_id,
                "teacher_id": requirement.teacher_id,
                "group": str(requirement.group_id),
                "subject": str(requirement.subject_id),
                "teacher": teacher_label(requirement.teacher_id),
            }

            chosen_teaching_blocks: Optional[List[TeachingBlock]] = None

            if context is not None:
                # Prova cada distribució candidata (les més equilibrades
                # primer, el bloc únic com a últim recurs) contra el
                # calendari/restriccions reals, i es queda amb la primera
                # que aconsegueix col·locar-se sencera.
                candidate_distributions = self._order_distributions_by_preference(distributions)
                # Parts d'1 h (sota la norma d'1,5 h) amb els mateixos dies: només si
                # cap distribució normal hi cap; i amb `relax_distribution_days`,
                # també repartir en més dies que el màxim.
                extra = self._extended_distributions(
                    requirement, block_generator, more_days=bool(context.configuration.get("relax_distribution_days"))
                )
                if context.configuration.get("enable_relaxation", False):
                    candidate_distributions = candidate_distributions + self._order_distributions_by_preference(extra)
                for distribution in candidate_distributions:
                    candidate_teaching_blocks = [
                        TeachingBlock(
                            id=block.id,
                            duration=block.duration,
                            order=block.order,
                            duration_blocks=block.duration_blocks,
                            preferred_room_id=(requirement.preferred_rooms[0] if requirement.preferred_rooms else None),
                            preferred_teacher_id=requirement.teacher_id,
                            fixed=bool(requirement.fixed_day and requirement.fixed_start),
                            fixed_day=requirement.fixed_day,
                            fixed_start=requirement.fixed_start,
                            metadata=metadata,
                        )
                        for block in distribution
                    ]

                    trial_scheduled = list(tentative_scheduled)
                    all_placed = True
                    # Quan una assignatura es reparteix en més d'un bloc (p.ex.
                    # "Màx. dies per repartir" = 2), cada bloc germà ha d'anar a
                    # un dia diferent dels seus germans: si no, els dos blocs
                    # acaben consecutius el mateix dia i la restricció de repartir
                    # en dies diferents queda sense efecte.
                    distribution_used_days: set = set()
                    for teaching_block in candidate_teaching_blocks:
                        excluded_days = distribution_used_days if len(candidate_teaching_blocks) > 1 else None
                        if excluded_days:
                            placement = self._placement_strategy.place(
                                teaching_block,
                                context,
                                trial_scheduled,
                                excluded_days=excluded_days,
                            )
                        else:
                            placement = self._placement_strategy.place(
                                teaching_block,
                                context,
                                trial_scheduled,
                            )
                        if placement is None:
                            all_placed = False
                            break
                        trial_scheduled.append(placement)
                        distribution_used_days.add(placement.day)

                    if all_placed:
                        chosen_teaching_blocks = candidate_teaching_blocks
                        tentative_scheduled = trial_scheduled
                        break

            if chosen_teaching_blocks is None:
                # Cap distribució s'ha pogut col·locar sencera (o no hi ha
                # context per provar-ho). Si l'assignació admet repartir-se
                # en més d'un dia ("Màx. dies per repartir" > 1), NO es cau
                # al bloc únic: es manté la distribució més repartida
                # permesa, perquè el generador principal pugui col·locar
                # cada sessió pel seu compte. Exemple real: el Taller de
                # 2n COM són 10h amb màxim 3 dies; amb la distribució
                # concentrada (un sol bloc de 10h) era impossible de
                # col·locar, i amb 3 sessions de 3,5h/3,5h/3h sí que s'hi
                # reparteix. Si només admet un dia, el bloc únic és l'única
                # opció i es manté el comportament anterior.
                fallback_distribution = (
                    self._widest_balanced_distribution(distributions)
                    if int(requirement.max_distribution_days or 1) > 1
                    else distributions[0]
                )
                chosen_teaching_blocks = [
                    TeachingBlock(
                        id=block.id,
                        duration=block.duration,
                        order=block.order,
                        duration_blocks=block.duration_blocks,
                        preferred_room_id=(requirement.preferred_rooms[0] if requirement.preferred_rooms else None),
                        preferred_teacher_id=requirement.teacher_id,
                        fixed=bool(requirement.fixed_day and requirement.fixed_start),
                        fixed_day=requirement.fixed_day,
                        fixed_start=requirement.fixed_start,
                        metadata=metadata,
                    )
                    for block in fallback_distribution
                ]

            blocks.extend(chosen_teaching_blocks)
        return blocks

    def _try_solver_repair(
        self,
        requirements: Sequence[TeachingRequirement],
        context: GenerationContext,
        proposals: Sequence[ScheduleProposal],
    ) -> Optional[ScheduleProposal]:
        """Intenta una proposta completa amb el solver exacte (opcional)."""
        if not solver_available():
            return None
        best = min(proposals, key=lambda item: len(item.warnings)) if proposals else None
        index_by_id = {requirement.id: index for index, requirement in enumerate(requirements)}
        hint = {}
        for activity in ((best.metadata or {}).get("scheduled_activities", []) if best is not None else []):
            block_metadata = activity.teaching_block.metadata or {}
            index = index_by_id.get(block_metadata.get("requirement_id"))
            if index is not None:
                hint[(index, activity.teaching_block.order)] = (activity.day, activity.start_timeslot.period)

        index_by_key = {
            (str(r.subject_id).strip(), str(r.group_id).strip(), str(r.teacher_id).strip()): index
            for index, r in enumerate(requirements)
        }
        pairs = []
        for pair in context.configuration.get("consecutive_pairs") or []:
            first, second = index_by_key.get(tuple(pair["a"])), index_by_key.get(tuple(pair["b"]))
            if first is not None and second is not None:
                pairs.append((first, second))

        try:
            placements = solve_requirements(
                requirements,
                context,
                time_limit_s=self._SOLVER_REPAIR_TIME_LIMIT_S,
                hint=hint,
                consecutive_pairs=pairs,
            )
        except Exception:  # el solver és opcional: mai ha de trencar la generació
            return None
        if not placements:
            return None

        scheduled_activities: List[ScheduledActivity] = []
        for index, order, duration, day, period in sorted(placements):
            requirement = requirements[index]
            block = TeachingBlock(
                id=f"solver-{requirement.id}-{order}",
                duration=0.5,
                order=order,
                duration_blocks=duration,
                preferred_room_id=(requirement.preferred_rooms[0] if requirement.preferred_rooms else None),
                preferred_teacher_id=requirement.teacher_id,
                fixed=bool(requirement.fixed_day and requirement.fixed_start),
                fixed_day=requirement.fixed_day,
                fixed_start=requirement.fixed_start,
                metadata={
                    "requirement_id": requirement.id,
                    "max_distribution_days": requirement.max_distribution_days,
                    "preferred_days": requirement.preferred_days,
                    "priority": requirement.priority,
                    "group_id": requirement.group_id,
                    "subject_id": requirement.subject_id,
                    "teacher_id": requirement.teacher_id,
                    "group": str(requirement.group_id),
                    "subject": str(requirement.subject_id),
                    "teacher": teacher_label(requirement.teacher_id),
                },
            )
            scheduled_activities.append(
                ScheduledActivity(
                    teaching_block=block,
                    day=day,
                    start_timeslot=TimeSlot(day=day, period=period),
                    duration=duration,
                    room_id=block.preferred_room_id,
                    teacher_id=block.preferred_teacher_id,
                    group_id=str(requirement.group_id),
                )
            )

        # Requeriments que el solver ha deixat fora perquè no tenen cap franja
        # vàlida possible: es conserven els seus avisos del voraç.
        placed_indexes = {index for index, _order, _duration, _day, _period in placements}
        carried_warnings: List[Any] = []
        for index, requirement in enumerate(requirements):
            if index in placed_indexes:
                continue
            label = (str(requirement.subject_id), teacher_label(requirement.teacher_id), str(requirement.group_id))
            found = [
                warning
                for warning in ((best.warnings if best is not None else []) or [])
                if isinstance(warning, dict)
                and (str(warning.get("subject")), str(warning.get("teacher")), str(warning.get("group"))) == label
            ]
            if not found:
                found = [
                    {
                        "id": requirement.id,
                        "label": f"No s'ha pogut col·locar {' · '.join(label)}",
                        "subject": label[0],
                        "teacher": label[1],
                        "group": label[2],
                        "reason": "No s'ha pogut col·locar.",
                        "constraints": ["No s'ha trobat cap franja vàlida per col·locar aquesta activitat."],
                    }
                ]
            carried_warnings.extend(found)

        # Regles que el solver ha hagut d'incomplir per poder col·locar-ho tot.
        day_names = (context.configuration or {}).get("day_names") or []
        for violation in getattr(placements, "violations", []) or []:
            if violation[0] == "same_subject":
                _kind, group, subject, day = violation
                day_label = day_names[day] if 0 <= day < len(day_names) else f"dia {day + 1}"
                items = [
                    activity for activity in scheduled_activities
                    if activity.day == day_label
                    and normalize_group_name(
                        (activity.teaching_block.metadata or {}).get("subject")
                    ) == normalize_group_name(subject)
                    and group in group_names(activity.group_id)
                ]
                actual_conflict = False
                for position, first in enumerate(items):
                    for other in items[position + 1:]:
                        first_teacher = str(first.teacher_id or "").strip().casefold()
                        other_teacher = str(other.teacher_id or "").strip().casefold()
                        if first_teacher and other_teacher and first_teacher != other_teacher:
                            continue
                        if group_break_between(
                            context.configuration,
                            group,
                            day_label,
                            first.start,
                            other.start,
                        ):
                            continue
                        actual_conflict = True
                        break
                    if actual_conflict:
                        break
                if actual_conflict:
                    carried_warnings.append(
                        f"No es compleix: l'assignatura {subject} es repeteix {day_label} al grup {group}."
                    )
            elif violation[0] == "teacher_days":
                _kind, teacher, limit, extra = violation
                carried_warnings.append(
                    f"No es compleix: {str(teacher).title()} ha de venir {limit + extra} dies (màxim {limit})."
                )

        # El solver no coneix la regla d'extrems de dia de les compartides GI/GP:
        # s'hi aplica el mateix repàs que a les propostes del voraç.
        scheduled_activities = self._arrange_shared_group_day_edges(scheduled_activities, context)

        proposal = self._build_proposal(scheduled_activities, carried_warnings, "phase-1", context)
        proposal.conflicts = self._detect_conflicts(proposal)
        breakdown = self._scorer.calculate(proposal, context)
        proposal.score = breakdown.total_score
        proposal.score_breakdown = breakdown
        proposal.metadata = {
            **(proposal.metadata or {}),
            "score_breakdown": breakdown,
            "ignores_preferred_days": False,
            **self._preference_metrics(scheduled_activities, context),
            "bounded_backtracking": False,
            "solver_repaired": True,
        }
        return proposal

    def _detect_conflicts(self, proposal: ScheduleProposal) -> List[Conflict]:
        conflicts: List[Conflict] = []
        activity_by_key: dict[tuple[str, str, str], Activity] = {}

        for activity in proposal.activities:
            teacher_ids = teacher_names(activity.teacher)
            conflict_found = None
            for teacher_id in teacher_ids:
                key = (teacher_id, activity.day, activity.start)
                existing = activity_by_key.get(key)
                if existing is not None and existing.id != activity.id:
                    conflict_found = existing
                    break

            if conflict_found is not None:
                conflicts.append(
                    Conflict(
                        type="teacher_conflict",
                        message=f"Teacher {teacher_label(activity.teacher)} has overlapping activities",
                        teacher=teacher_label(activity.teacher),
                        day=activity.day,
                        start=activity.start,
                        activities=[conflict_found.id, activity.id],
                    )
                )
                continue

            for teacher_id in teacher_ids:
                key = (teacher_id, activity.day, activity.start)
                activity_by_key[key] = activity

        return conflicts

    def _try_local_reorganization(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        scheduled_activities: List[ScheduledActivity],
    ) -> Optional[ScheduledActivity]:
        """Move one flexible block aside to make room for a constrained one."""
        for index, displaced in enumerate(list(scheduled_activities)):
            if displaced.teaching_block.fixed:
                continue
            if not self._blocks_share_scheduling_resource(teaching_block, displaced, context):
                continue

            remaining = scheduled_activities[:index] + scheduled_activities[index + 1 :]
            replacement = self._placement_strategy.place(teaching_block, context, remaining)
            if replacement is None:
                continue

            displaced_replacement = self._placement_strategy.place(
                displaced.teaching_block,
                context,
                remaining + [replacement],
            )
            if displaced_replacement is None:
                continue

            scheduled_activities[:] = remaining + [displaced_replacement]
            return replacement

        return None

    _EJECTION_MAX_BLOCKERS = 4

    def _try_window_ejection(
        self,
        teaching_block: TeachingBlock,
        context: GenerationContext,
        scheduled_activities: List[ScheduledActivity],
    ) -> Optional[ScheduledActivity]:
        """Últim recurs per a un bloc que no cap enlloc: busca una finestra
        (dia i hora) on el bloc encabiria si se'n treuen les poques activitats
        flexibles que hi xoquen (fins a 4), el col·loca allà i torna a
        col·locar les activitats desplaçades en altres franges, sempre amb
        les mateixes restriccions que `place()`. Si alguna de les desplaçades
        no troba lloc, es descarta aquella finestra i no es canvia res."""
        required = teaching_block.duration_blocks or 1
        strategy = self._placement_strategy
        place_at_slot = getattr(strategy, "place_at_slot", None)
        if not callable(place_at_slot):
            return None

        candidates = []
        for day in context.school_calendar.days:
            for period in range(0, context.school_calendar.periods_per_day - required + 1):
                end = period + required
                blockers = [
                    activity for activity in scheduled_activities
                    if activity.day == day
                    and activity.start_timeslot.period < end
                    and period < activity.start_timeslot.period + activity.duration
                    and self._blocks_share_scheduling_resource(teaching_block, activity, context)
                ]
                if len(blockers) > self._EJECTION_MAX_BLOCKERS:
                    continue
                if any(getattr(item.teaching_block, "fixed", False) or getattr(item.teaching_block, "fixed_day", None) for item in blockers):
                    continue
                candidates.append((len(blockers), sum(item.duration for item in blockers), day, period, blockers))

        candidates.sort(key=lambda entry: (entry[0], entry[1], entry[2], entry[3]))
        for _, _, day, period, blockers in candidates:
            remaining = [activity for activity in scheduled_activities if all(activity is not blocker for blocker in blockers)]
            placement = place_at_slot(teaching_block, context, remaining, TimeSlot(day=day, period=period))
            if placement is None:
                continue
            replaced: List[ScheduledActivity] = []
            valid = True
            for blocker in sorted(blockers, key=lambda item: -item.duration):
                moved = strategy.place(blocker.teaching_block, context, remaining + [placement] + replaced)
                if moved is None:
                    valid = False
                    break
                replaced.append(moved)
            if valid:
                scheduled_activities[:] = remaining + replaced
                return placement
        return None

    @staticmethod
    def _blocks_share_scheduling_resource(
        candidate: TeachingBlock,
        scheduled: ScheduledActivity,
        context: GenerationContext,
    ) -> bool:
        candidate_metadata = candidate.metadata or {}
        scheduled_block = scheduled.teaching_block
        scheduled_metadata = scheduled_block.metadata or {}

        candidate_group = candidate_metadata.get("group_id") or candidate_metadata.get("group")
        scheduled_group = scheduled.group_id or scheduled_metadata.get("group_id") or scheduled_metadata.get("group")
        if candidate_group and scheduled_group:
            candidate_parent, _ = parent_and_quarter(candidate_group, candidate_metadata.get("subject"))
            scheduled_parent, _ = parent_and_quarter(scheduled_group, scheduled_metadata.get("subject"))
            if set(group_names(candidate_parent)) & set(group_names(scheduled_parent)):
                return True

        candidate_teachers = set(teacher_names(candidate.preferred_teacher_id or candidate_metadata.get("teacher")))
        scheduled_teachers = set(teacher_names(scheduled.teacher_id or scheduled_block.preferred_teacher_id or scheduled_metadata.get("teacher")))
        if candidate_teachers & scheduled_teachers:
            return True

        if context.configuration.get("room_constraints_enabled", False):
            candidate_room = candidate.preferred_room_id
            scheduled_room = scheduled.room_id or scheduled_block.preferred_room_id
            if candidate_room and candidate_room == scheduled_room:
                return True

        return False

    @staticmethod
    def _build_pair_partners(
        blocks: Sequence[TeachingBlock], context: GenerationContext
    ) -> dict:
        """{id_bloc: [(tipus, bloc_parella), ...]} amb tipus "consecutive"
        (columna "Consecutiva amb": una darrere l'altra el mateix dia) o
        "quarter" (1Q i 2Q del mateix professor que comparteixen algun grup:
        han d'anar a la mateixa franja)."""
        partners: dict = {}

        def add(first: TeachingBlock, second: TeachingBlock, kind: str) -> None:
            partners.setdefault(first.id, []).append((kind, second))
            partners.setdefault(second.id, []).append((kind, first))

        def key(block: TeachingBlock) -> tuple:
            metadata = block.metadata or {}
            return (
                str(metadata.get("subject") or "").strip().casefold(),
                str(metadata.get("group_id") or metadata.get("group") or "").strip().casefold(),
                str(block.preferred_teacher_id or "").strip().casefold(),
            )

        blocks_by_key: dict = {}
        for block in blocks:
            blocks_by_key.setdefault(key(block), []).append(block)

        for pair in context.configuration.get("consecutive_pairs") or []:
            first_key = tuple(str(part or "").strip().casefold() for part in pair["a"])
            second_key = tuple(str(part or "").strip().casefold() for part in pair["b"])
            if first_key == second_key:
                continue
            for first in blocks_by_key.get(first_key, []):
                for second in blocks_by_key.get(second_key, []):
                    add(first, second, "consecutive")

        quartered = [
            block for block in blocks
            if quarter_suffix((block.metadata or {}).get("subject")) is not None
            or quarter_suffix((block.metadata or {}).get("group")) is not None
        ]
        for index, first in enumerate(quartered):
            first_meta = first.metadata or {}
            first_teachers = set(teacher_names(first.preferred_teacher_id))
            if not first_teachers:
                continue
            for second in quartered[index + 1:]:
                second_meta = second.metadata or {}
                if first_teachers.isdisjoint(teacher_names(second.preferred_teacher_id)):
                    continue
                if is_valid_quarter_pair(
                    first_meta.get("group_id") or first_meta.get("group"),
                    first_meta.get("subject"),
                    second_meta.get("group_id") or second_meta.get("group"),
                    second_meta.get("subject"),
                ):
                    add(first, second, "quarter")
        return partners

    def _count_unjoined_pairs(self, activities: Sequence[ScheduledActivity], context: GenerationContext) -> int:
        """Comptabilitza assignacions consecutives col·locades sense quedar seguides."""
        by_assignment: dict = {}
        for activity in activities:
            metadata = activity.teaching_block.metadata or {}
            key = (
                str(metadata.get("subject") or "").strip().casefold(),
                str(metadata.get("group_id") or metadata.get("group") or "").strip().casefold(),
                str(metadata.get("teacher") or "").strip().casefold(),
            )
            by_assignment.setdefault(key, []).append(activity)

        unjoined = 0
        for pair in context.configuration.get("consecutive_pairs") or []:
            first_key = tuple(str(part or "").strip().casefold() for part in pair["a"])
            second_key = tuple(str(part or "").strip().casefold() for part in pair["b"])
            firsts, seconds = by_assignment.get(first_key, []), by_assignment.get(second_key, [])
            if not firsts or not seconds:
                continue
            joined = any(
                first.day == second.day
                and (
                    first.start_timeslot.period + first.duration == second.start_timeslot.period
                    or second.start_timeslot.period + second.duration == first.start_timeslot.period
                )
                for first in firsts
                for second in seconds
            )
            if not joined:
                unjoined += 1
        return unjoined

    def _preference_metrics(
        self,
        activities: Sequence[ScheduledActivity],
        context: GenerationContext,
    ) -> dict:
        day_names = context.configuration.get("day_names") or []
        preferences = []
        shared_group_activities = []
        for activity in activities:
            metadata = activity.teaching_block.metadata or {}
            preferences.append((activity.day, metadata.get("preferred_days")))

        all_activities = (
            list(context.existing_scheduled_activities)
            + list(context.fixed_activities)
            + list(activities)
        )
        for activity in all_activities:
            metadata = activity.teaching_block.metadata or {}
            group_id = activity.group_id or metadata.get("group_id") or metadata.get("group") or ""
            subject = metadata.get("subject")
            if (
                metadata.get("synthetic")
                or is_non_class_subject(subject)
                or is_non_lective_tutoria(subject, group_id)
            ):
                continue
            shared_group_activities.append(
                (
                    group_id,
                    activity.day,
                    activity.start_timeslot.period,
                    activity.duration,
                )
            )

        return {
            "unjoined_consecutive_count": self._count_unjoined_pairs(activities, context),
            "shared_group_not_edge_count": SchedulePreferencePolicy.shared_group_day_edge_violations(
                shared_group_activities
            ),
            "preferred_day_misses": SchedulePreferencePolicy.preferred_day_misses(
                preferences,
                day_names,
            ),
        }

    @staticmethod
    def _activity_preference_rank(
        metrics: dict,
        *,
        unplaced_activities: int,
        ignores_preferred_days: bool,
    ) -> tuple:
        return SchedulePreferencePolicy.ranking_key(
            hard_conflicts=0,
            unplaced_activities=unplaced_activities,
            unjoined_consecutive_pairs=metrics["unjoined_consecutive_count"],
            shared_group_not_edge=metrics["shared_group_not_edge_count"],
            preferred_day_misses=metrics["preferred_day_misses"],
            ignores_preferred_days=ignores_preferred_days,
            quality_score=0,
        )

    @staticmethod
    def _consecutive_ids(pair_partners: dict) -> set:
        return {
            block_id
            for block_id, partners in pair_partners.items()
            if any(kind == "consecutive" for kind, _ in partners)
        }

    def _fixed_day_first(self, blocks: Sequence[TeachingBlock]) -> List[TeachingBlock]:
        """Manté l'ordre relatiu de cada llista (sort estable) però posa
        primer els blocs amb dia fix, perquè el motor els col·loqui abans
        que les activitats flexibles puguin ocupar-los la franja. Després
        col·loca les parelles "Consecutiva amb" abans de la resta i ordena
        cada grup per prioritat."""
        return sorted(
            blocks,
            key=lambda block: (
                0 if getattr(block, "fixed", False) else 1,
                0 if block.id in getattr(self, "_consecutive_block_ids", ()) else 1,
                0 if getattr(block, "preferred_room_id", None) else 1,  # amb aula assignada primer
                int((block.metadata or {}).get("priority") or 2),
            ),
        )

    def _quarter_pair_anchor_key(self, block: TeachingBlock) -> tuple:
        """Clau d'ordenació que posa primer els blocs 1Q/2Q que afecten més
        d'un grup (p.ex. 'GI, GP'), perquè ancoren la franja comuna de la
        parella, i després ordena els blocs per durada descendent."""
        metadata = block.metadata or {}
        subject = metadata.get("subject")
        group = metadata.get("group") or metadata.get("group_id")
        is_combined_quarter = quarter_suffix(subject) is not None and len(group_names(group)) > 1
        return (0 if is_combined_quarter else 1, -(block.duration_blocks or 0))

    def _build_orderings(self, teaching_blocks: Sequence[TeachingBlock], context: GenerationContext) -> List[List[TeachingBlock]]:
        blocks = list(teaching_blocks)
        orderings = [self._fixed_day_first(blocks), self._fixed_day_first(list(reversed(blocks)))]

        sorted_by_duration_desc = sorted(blocks, key=lambda block: block.duration_blocks or 0, reverse=True)
        sorted_by_duration_asc = sorted(blocks, key=lambda block: block.duration_blocks or 0)
        orderings.extend([self._fixed_day_first(sorted_by_duration_desc), self._fixed_day_first(sorted_by_duration_asc)])

        # Nova ordenació: primer els blocs 1Q/2Q que afecten MÉS d'un grup
        # (p.ex. "Ll. Tec. Audio UF3 2Q" a "GI, GP"). Són els més restringits
        # (necessiten tots els seus grups lliures alhora) i així ancoren una
        # franja comuna; la seva parella 1Q/2Q d'un sol grup s'hi acaba
        # enganxant (via `_try_quarter_pair_slot`). La resta, dels blocs més
        # llargs als més curts, per encabir primer les peces més difícils.
        orderings.append(
            self._fixed_day_first(sorted(blocks, key=self._quarter_pair_anchor_key))
        )

        if context.random_seed is not None:
            rng = random.Random(context.random_seed)
            shuffled = list(blocks)
            rng.shuffle(shuffled)
            orderings.append(self._fixed_day_first(shuffled))
        else:
            orderings.append(self._fixed_day_first(list(blocks)))

        unique_orderings: List[List[TeachingBlock]] = []
        seen = set()
        for ordering in orderings:
            key = tuple(block.id for block in ordering)
            if key not in seen:
                seen.add(key)
                unique_orderings.append(ordering)

        return unique_orderings

    _BALANCE_MAX_MOVES = 40
    _BALANCE_MIN_DIFFERENCE_SLOTS = 2  # no toquem grups amb menys d'1 h de diferència

    @staticmethod
    def _group_day_intervals(activities: Sequence[ScheduledActivity]) -> dict:
        """{grup: {dia: [(inici, fi), ...]}} (els grups combinats compten per a
        cadascun dels grups implicats)."""
        by_group: dict = {}
        for activity in activities:
            interval = (activity.start_timeslot.period, activity.start_timeslot.period + activity.duration)
            for group in group_names(activity.group_id):
                by_group.setdefault(group, {}).setdefault(activity.day, []).append(interval)
        return by_group

    @staticmethod
    def _occupied_slots(intervals: Sequence[tuple]) -> int:
        occupied = set()
        for start, end in intervals:
            occupied.update(range(start, end))
        return len(occupied)

    def _group_imbalance(self, activities: Sequence[ScheduledActivity]) -> int:
        """Suma, per grup, de la diferència (en franges) entre el dia més
        carregat i el menys carregat. Les parelles 1Q/2Q a la mateixa franja
        compten un sol cop."""
        total = 0
        for per_day in self._group_day_intervals(activities).values():
            loads = [self._occupied_slots(intervals) for intervals in per_day.values()]
            if len(loads) > 1:
                total += max(loads) - min(loads)
        return total

    @staticmethod
    def _teacher_gap_slots_total(activities: Sequence[ScheduledActivity]) -> int:
        by_teacher_day: dict = {}
        for activity in activities:
            interval = (activity.start_timeslot.period, activity.start_timeslot.period + activity.duration)
            for teacher in teacher_names(activity.teacher_id):
                by_teacher_day.setdefault((teacher.casefold(), activity.day), []).append(interval)
        total = 0
        for intervals in by_teacher_day.values():
            merged: list = []
            for start, end in sorted(intervals):
                if merged and start <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], end))
                else:
                    merged.append((start, end))
            total += sum(merged[i][0] - merged[i - 1][1] for i in range(1, len(merged)))
        return total

    def _group_gap_slots_total(self, activities: Sequence[ScheduledActivity]) -> int:
        """Franges buides dins de l'horari dels grups (entre primera i última
        classe de cada dia)."""
        total = 0
        for per_day in self._group_day_intervals(activities).values():
            for intervals in per_day.values():
                merged: list = []
                for start, end in sorted(intervals):
                    if merged and start <= merged[-1][1]:
                        merged[-1] = (merged[-1][0], max(merged[-1][1], end))
                    else:
                        merged.append((start, end))
                total += sum(merged[i][0] - merged[i - 1][1] for i in range(1, len(merged)))
        return total

    def _is_balance_movable(self, activity: ScheduledActivity, group: str, activities: Sequence[ScheduledActivity]) -> bool:
        block = activity.teaching_block
        if getattr(block, "fixed", False) or getattr(block, "fixed_day", None):
            return False
        subject = (block.metadata or {}).get("subject")
        _, quarter = parent_and_quarter(activity.group_id, subject)
        if quarter is not None:
            return False  # les parelles 1Q/2Q no es toquen
        start = activity.start_timeslot.period
        end = start + activity.duration
        same_group_day = [
            other for other in activities
            if other is not activity
            and other.day == activity.day
            and group in group_names(other.group_id)
        ]
        # Cap altra activitat del grup a la mateixa franja (parella alineada).
        if any(
            other.start_timeslot.period < end and start < other.start_timeslot.period + other.duration
            for other in same_group_day
        ):
            return False
        # Només es mouen classes de l'extrem del dia, perquè no hi quedi un forat.
        day_start = min([start] + [other.start_timeslot.period for other in same_group_day])
        day_end = max([end] + [other.start_timeslot.period + other.duration for other in same_group_day])
        return start == day_start or end == day_end

    def _balance_group_days(
        self,
        activities: List[ScheduledActivity],
        context: GenerationContext,
    ) -> List[ScheduledActivity]:
        """Millora, després de col·locar, l'equilibri d'hores entre els dies de
        cada grup: prova de moure classes soltes del dia més carregat a un
        altre dia, però només si la col·locació passa per les MATEIXES
        restriccions que la col·locació normal (`place`) i el resultat no
        empitjora els forats dels professors. Cada moviment redueix
        estrictament el desequilibri, per tant sempre acaba."""
        if not context.configuration.get("balance_group_days", True) or not activities:
            return activities

        days = list(context.school_calendar.days)
        activities = list(activities)

        for _ in range(self._BALANCE_MAX_MOVES):
            imbalance_before = self._group_imbalance(activities)
            teacher_gaps_before = self._teacher_gap_slots_total(activities)
            group_gaps_before = self._group_gap_slots_total(activities)
            moved = False

            loads = {
                group: {day: self._occupied_slots(intervals) for day, intervals in per_day.items()}
                for group, per_day in self._group_day_intervals(activities).items()
            }
            ordered_groups = sorted(
                (group for group, per_day in loads.items() if len(per_day) > 1),
                key=lambda group: -(max(loads[group].values()) - min(loads[group].values())),
            )

            for group in ordered_groups:
                per_day = loads[group]
                if max(per_day.values()) - min(per_day.values()) < self._BALANCE_MIN_DIFFERENCE_SLOTS:
                    break
                heavy_day = max(per_day, key=per_day.get)
                candidates = [
                    activity for activity in activities
                    if activity.day == heavy_day
                    and group in group_names(activity.group_id)
                    and self._is_balance_movable(activity, group, activities)
                ]
                candidates.sort(key=lambda activity: activity.duration)

                for activity in candidates:
                    others = [other for other in activities if other is not activity]
                    requirement_id = (activity.teaching_block.metadata or {}).get("requirement_id")
                    sibling_days = {
                        other.day for other in others
                        if requirement_id and (other.teaching_block.metadata or {}).get("requirement_id") == requirement_id
                    }
                    for target_day in sorted(days, key=lambda day: per_day.get(day, 0)):
                        if target_day == heavy_day or target_day in sibling_days:
                            continue
                        if per_day.get(target_day, 0) + activity.duration >= per_day[heavy_day]:
                            continue  # no milloraria l'equilibri d'aquest grup
                        placement = self._placement_strategy.place(
                            activity.teaching_block,
                            context,
                            others,
                            excluded_days=set(days) - {target_day},
                        )
                        if placement is None or placement.day != target_day:
                            continue
                        trial = others + [placement]
                        if (
                            self._group_imbalance(trial) < imbalance_before
                            and self._teacher_gap_slots_total(trial) <= teacher_gaps_before
                            and self._group_gap_slots_total(trial) <= group_gaps_before
                        ):
                            activities = trial
                            moved = True
                            break
                    if moved:
                        break
                if moved:
                    break

            if not moved:
                break

        return activities

    _QUARTER_MAX_MOVES = 30

    @staticmethod
    def _quarter_of(activity: ScheduledActivity) -> Optional[str]:
        subject = (activity.teaching_block.metadata or {}).get("subject")
        return parent_and_quarter(activity.group_id, subject)[1]

    @staticmethod
    def _parent_group_set(activity: ScheduledActivity) -> set:
        subject = (activity.teaching_block.metadata or {}).get("subject")
        parent = parent_and_quarter(activity.group_id, subject)[0]
        return set(group_names(parent)) or {parent}

    def _is_lone_quarter(self, activity: ScheduledActivity, activities: Sequence[ScheduledActivity]) -> bool:
        quarter = self._quarter_of(activity)
        if quarter is None:
            return False
        start = activity.start_timeslot.period
        end = start + activity.duration
        parents = self._parent_group_set(activity)
        for other in activities:
            if other is activity or other.day != activity.day:
                continue
            other_quarter = self._quarter_of(other)
            if other_quarter is None or other_quarter == quarter:
                continue
            if not parents & self._parent_group_set(other):
                continue
            if other.start_timeslot.period < end and start < other.start_timeslot.period + other.duration:
                return False
        return True

    def _is_off_group_edge(self, activity: ScheduledActivity, activities: Sequence[ScheduledActivity]) -> bool:
        """Cert si l'activitat no és ni la primera ni l'última de l'horari del
        seu grup aquell dia."""
        groups = set(group_names(activity.group_id))
        same_day = [
            other for other in activities
            if other.day == activity.day and groups & set(group_names(other.group_id))
        ]
        if not same_day:
            return False
        start = activity.start_timeslot.period
        end = start + activity.duration
        first = min(other.start_timeslot.period for other in same_day)
        last = max(other.start_timeslot.period + other.duration for other in same_day)
        return start > first and end < last

    def _misplaced_lone_quarters(self, activities: Sequence[ScheduledActivity]) -> List[ScheduledActivity]:
        return [
            activity for activity in activities
            if self._is_lone_quarter(activity, activities) and self._is_off_group_edge(activity, activities)
        ]

    def _paired_quarters(self, activities: Sequence[ScheduledActivity]) -> List[tuple]:
        """Parelles (1Q, 2Q) que comparteixen franja i algun grup pare."""
        firsts = [a for a in activities if self._quarter_of(a) == "1q"]
        seconds = [a for a in activities if self._quarter_of(a) == "2q"]
        pairs = []
        for first in firsts:
            for second in seconds:
                if first.day != second.day:
                    continue
                if not self._parent_group_set(first) & self._parent_group_set(second):
                    continue
                first_end = first.start_timeslot.period + first.duration
                second_end = second.start_timeslot.period + second.duration
                if first.start_timeslot.period < second_end and second.start_timeslot.period < first_end:
                    pairs.append((first, second))
        return pairs

    def _misplaced_unequal_pairs(self, activities: Sequence[ScheduledActivity]) -> List[tuple]:
        """Parelles 1Q/2Q de durada diferent (o que no comencen alhora) que NO
        són a l'últim tram del dia del grup: durant el quadrimestre de la
        classe més curta quedaria un forat entre classes. Una parella
        desigual ha de ser l'última cosa del dia del grup."""
        misplaced = []
        for first, second in self._paired_quarters(activities):
            if first.start_timeslot.period == second.start_timeslot.period and first.duration == second.duration:
                continue
            shared = self._parent_group_set(first) & self._parent_group_set(second)
            shorter_end = min(
                first.start_timeslot.period + first.duration,
                second.start_timeslot.period + second.duration,
            )
            if any(
                other is not first and other is not second
                and other.day == first.day
                and shared & set(group_names(other.group_id))
                and other.start_timeslot.period >= shorter_end
                for other in activities
            ):
                misplaced.append((first, second))
        return misplaced

    def _quarter_violations(self, activities: Sequence[ScheduledActivity]) -> int:
        """1Q/2Q sols fora d'extrem + parelles desiguals que no acaben el dia."""
        return len(self._misplaced_lone_quarters(activities)) + len(self._misplaced_unequal_pairs(activities))

    def _pair_to_end_options(
        self,
        first: ScheduledActivity,
        second: ScheduledActivity,
        activities: Sequence[ScheduledActivity],
        context: GenerationContext,
    ) -> List[List[ScheduledActivity]]:
        """Reordena el dia del grup perquè la parella quedi al final: les
        classes que hi havia darrere passen davant, tantes franges com ocupa
        la parella, i la parella es posa després. Cada classe moguda passa per
        les restriccions de `place()`."""
        if first.start_timeslot.period != second.start_timeslot.period:
            return []
        shared = self._parent_group_set(first) & self._parent_group_set(second)
        start = first.start_timeslot.period
        span = max(first.duration, second.duration)
        pair_end = start + span
        after = [
            other for other in activities
            if other is not first and other is not second
            and other.day == first.day
            and shared & set(group_names(other.group_id))
            and other.start_timeslot.period >= min(start + first.duration, start + second.duration)
        ]
        if not after or any(item.start_timeslot.period < pair_end for item in after):
            return []
        movers = [first, second] + after
        if not all(self._is_quarter_movable(item) for item in movers):
            return []

        group_end = max(item.start_timeslot.period + item.duration for item in after)
        rest = [other for other in activities if all(other is not mover for mover in movers)]
        placed: List[ScheduledActivity] = []
        plan = [(item, item.start_timeslot.period - span) for item in sorted(after, key=lambda i: i.start_timeslot.period)]
        plan += [(first, group_end - span), (second, group_end - span)]
        for item, new_period in plan:
            placement = self._placement_strategy.place_at_slot(
                item.teaching_block, context, rest + placed, TimeSlot(day=first.day, period=new_period)
            )
            if placement is None:
                return []
            placed.append(placement)
        return [rest + placed]

    @staticmethod
    def _is_quarter_movable(activity: ScheduledActivity) -> bool:
        block = activity.teaching_block
        return not (getattr(block, "fixed", False) or getattr(block, "fixed_day", None))

    _REPAIR_MAX_MOVES = 40
    _LUNCH_START = "12:00"
    _LUNCH_END = "16:00"
    _LUNCH_SLOTS = 2
    # Cap grup pot tenir un forat de 2 o més franges en un dia, excepte 1r COM
    # els dimecres (el dinar enmig de la jornada). Un forat d'una franja és vàlid.
    _LUNCH_GAP_EXCEPTIONS: set = set()  # les franges no disponibles ja no compten com a forat

    def _group_gap_violations(self, proposal: ScheduleProposal, context: GenerationContext) -> int:
        """Nombre de (grup, dia) amb un forat de 2 o més franges a la proposta."""
        activities = (proposal.metadata or {}).get("scheduled_activities") or []
        if not activities:
            return 0
        return sum(1 for value in self._group_day_gaps(activities, context).values() if value > 1)

    def _group_day_gaps(self, activities: Sequence[ScheduledActivity], context: GenerationContext) -> dict:
        """{(grup, dia): franges buides netes}. Cap forat es descompta, excepte
        els dies de dinar de la jornada (`_LUNCH_GAP_EXCEPTIONS`), que no compten."""
        day_names = [str(name or "").strip().casefold() for name in (context.configuration.get("day_names") or [])]

        result = {}
        # Franges no disponibles de cada grup (p. ex. dinar): no són un forat.
        unavailable: dict = {}
        for blocked_activity in context.existing_scheduled_activities:
            if not (blocked_activity.metadata or {}).get("synthetic"):
                continue
            for name in group_names(blocked_activity.group_id):
                for period in range(
                    blocked_activity.start_timeslot.period,
                    blocked_activity.start_timeslot.period + blocked_activity.duration,
                ):
                    unavailable.setdefault(str(name).casefold(), set()).add((blocked_activity.day, period))
        def quarter_of(activity) -> Optional[str]:
            return _parent_and_quarter(activity.group_id, (activity.teaching_block.metadata or {}).get("subject"))[1]

        def compute(view_activities) -> None:
            for group, per_day in self._group_day_intervals(view_activities).items():
                for day, intervals in per_day.items():
                    if (str(group).casefold(), day_names[day] if 0 <= day < len(day_names) else "") in self._LUNCH_GAP_EXCEPTIONS:
                        result[(group, day)] = result.get((group, day), 0)
                        continue
                    merged: list = []
                    for start, end in sorted(intervals):
                        if merged and start <= merged[-1][1]:
                            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
                        else:
                            merged.append((start, end))
                    holes = [(merged[i - 1][1], merged[i][0]) for i in range(1, len(merged))]
                    blocked = unavailable.get(str(group).casefold(), set())
                    free = sum(1 for start, end in holes for period in range(start, end) if (day, period) not in blocked)
                    result[(group, day)] = max(result.get((group, day), 0), free)

        # Els forats es compten per quadrimestre: l'1Q i el 2Q no se solapen i una
        # classe de l'altre quadrimestre no pot tapar el forat d'aquest.
        quarters = {quarter_of(activity) for activity in activities} - {None}
        if not quarters:
            compute(activities)
        else:
            for view in sorted(quarters):
                compute([activity for activity in activities if quarter_of(activity) in (None, view)])
        return result

    def _gap_score(self, activities: Sequence[ScheduledActivity], context: GenerationContext) -> tuple:
        gaps = self._group_day_gaps(activities, context)
        return (sum(1 for value in gaps.values() if value > 1), sum(gaps.values()))

    def _repair_group_gaps(
        self,
        activities: List[ScheduledActivity],
        context: GenerationContext,
    ) -> List[ScheduledActivity]:
        """Tanca els forats de l'horari dels grups (màxim una franja buida,
        descomptant 1 h de dinar): desplaça cap al forat les classes que hi ha
        a un costat. Cada classe moguda passa per les MATEIXES restriccions que
        `place()`, i el resultat no pot empitjorar els forats dels professors
        ni deixar 1Q/2Q sols enmig de l'horari del grup."""
        if not context.configuration.get("repair_group_gaps", True) or not activities:
            return activities

        activities = list(activities)
        strategy = self._placement_strategy

        for _ in range(self._REPAIR_MAX_MOVES):
            gap_before = self._gap_score(activities, context)
            if gap_before[0] == 0:
                break
            teacher_before = self._teacher_gap_slots_total(activities)
            lone_before = self._quarter_violations(activities)
            gaps = self._group_day_gaps(activities, context)
            targets = sorted((key for key, value in gaps.items() if value > 1), key=lambda key: -gaps[key])

            best = None
            for group, day in targets:
                day_items = [
                    item for item in activities
                    if item.day == day and group in group_names(item.group_id)
                ]
                intervals = sorted(
                    {(item.start_timeslot.period, item.start_timeslot.period + item.duration) for item in day_items}
                )
                merged: list = []
                for start, end in intervals:
                    if merged and start <= merged[-1][1]:
                        merged[-1] = (merged[-1][0], max(merged[-1][1], end))
                    else:
                        merged.append((start, end))
                for index in range(1, len(merged)):
                    hole_start, hole_end = merged[index - 1][1], merged[index][0]
                    size = hole_end - hole_start
                    for amount in sorted({size, max(1, size - self._LUNCH_SLOTS)}, reverse=True):
                        after = [item for item in day_items if item.start_timeslot.period >= hole_end]
                        before = [item for item in day_items if item.start_timeslot.period + item.duration <= hole_start]
                        plans = [
                            [(item, item.start_timeslot.period - amount) for item in after],
                            [(item, item.start_timeslot.period + amount) for item in before],
                        ]
                        for plan in plans:
                            if not plan or not all(self._is_quarter_movable(item) for item, _ in plan):
                                continue
                            movers = [item for item, _ in plan]
                            rest = [other for other in activities if all(other is not mover for mover in movers)]
                            placed: List[ScheduledActivity] = []
                            valid = True
                            for item, new_period in sorted(plan, key=lambda entry: entry[1]):
                                placement = strategy.place_at_slot(
                                    item.teaching_block, context, rest + placed, TimeSlot(day=day, period=new_period)
                                )
                                if placement is None:
                                    valid = False
                                    break
                                placed.append(placement)
                            if not valid:
                                continue
                            trial = rest + placed
                            score = self._gap_score(trial, context)
                            if (
                                score < gap_before
                                and self._teacher_gap_slots_total(trial) <= teacher_before
                                and self._quarter_violations(trial) <= lone_before
                            ):
                                key = (score, self._teacher_gap_slots_total(trial), len(movers))
                                if best is None or key < best[0]:
                                    best = (key, trial)
                if best is not None:
                    break

            if best is None:
                # Si cap desplaçament dins del dia tanca el forat, es prova de
                # passar una classe del dia amb forat a un altre dia.
                days = list(context.school_calendar.days)
                for group, day in targets:
                    movable = [
                        item for item in activities
                        if item.day == day and group in group_names(item.group_id) and self._is_quarter_movable(item)
                    ]
                    for item in movable:
                        others = [other for other in activities if other is not item]
                        requirement_id = (item.teaching_block.metadata or {}).get("requirement_id")
                        sibling_days = {
                            other.day for other in others
                            if requirement_id and (other.teaching_block.metadata or {}).get("requirement_id") == requirement_id
                        }
                        for target_day in days:
                            if target_day == day or target_day in sibling_days:
                                continue
                            placement = strategy.place(
                                item.teaching_block, context, others, excluded_days=set(days) - {target_day}
                            )
                            if placement is None or placement.day != target_day:
                                continue
                            trial = others + [placement]
                            score = self._gap_score(trial, context)
                            if (
                                score < gap_before
                                and self._teacher_gap_slots_total(trial) <= teacher_before
                                and self._quarter_violations(trial) <= lone_before
                            ):
                                key = (score, self._teacher_gap_slots_total(trial), 1)
                                if best is None or key < best[0]:
                                    best = (key, trial)
                    if best is not None:
                        break

            if best is None:
                break
            activities = best[1]

        return activities

    @staticmethod
    def _are_adjacent(first: ScheduledActivity, second: ScheduledActivity) -> bool:
        if first.day != second.day:
            return False
        first_start, second_start = first.start_timeslot.period, second.start_timeslot.period
        return first_start + first.duration == second_start or second_start + second.duration == first_start

    def _consecutive_options(
        self,
        first: ScheduledActivity,
        second: ScheduledActivity,
        activities: Sequence[ScheduledActivity],
        context: GenerationContext,
    ) -> List[List[ScheduledActivity]]:
        """Col·loca `second` just darrere `first`. Si aquella franja és
        ocupada per altres classes dels mateixos grups, aquestes es desplacen
        (cap endavant o cap endarrere) tantes franges com dura `second`, de
        manera que no quedi cap forat nou. Cada classe moguda passa per les
        restriccions de `place()`."""
        duration = second.duration
        shared = set(group_names(first.group_id)) | set(group_names(second.group_id))
        first_start = first.start_timeslot.period
        first_end = first_start + first.duration
        second_start = second.start_timeslot.period
        day_items = [
            other for other in activities
            if other.day == first.day and shared & set(group_names(other.group_id))
            and other is not first and other is not second
        ]

        if second.day == first.day and second_start >= first_end:
            between = [o for o in day_items if first_end <= o.start_timeslot.period < second_start]
            plan = [(second, first_end)] + [(o, o.start_timeslot.period + duration) for o in between]
            movers = [second] + between
        elif second.day == first.day:
            between = [o for o in day_items if second_start + duration <= o.start_timeslot.period < first_end]
            between.append(first)
            plan = [(o, o.start_timeslot.period - duration) for o in between] + [(second, first_end - duration)]
            movers = [second] + between
        else:
            after = [o for o in day_items if o.start_timeslot.period >= first_end]
            plan = [(second, first_end)] + [(o, o.start_timeslot.period + duration) for o in after]
            movers = [second] + after

        plans = [(plan, movers)]
        # Variant: `second` s'enganxa PER DARRERE de `first` (abans de l'hora
        # d'inici de `first`) quan és al mateix dia i ja era abans.
        second_end = second_start + duration
        if second.day == first.day and second_end <= first_start:
            between_before = [o for o in day_items if second_end <= o.start_timeslot.period < first_start]
            plans.append(
                (
                    [(o, o.start_timeslot.period - duration) for o in between_before] + [(second, first_start - duration)],
                    [second] + between_before,
                )
            )

        options: List[List[ScheduledActivity]] = []
        for plan, movers in plans:
            if not all(self._is_quarter_movable(item) for item in movers):
                continue
            rest = [other for other in activities if all(other is not mover for mover in movers)]
            ascending = sorted(plan, key=lambda entry: entry[1])
            # L'ordre de col·locació importa: en estats intermedis un forat
            # transitori pot fer fallar la comprovació de forats del grup.
            orders = [
                ascending,
                list(reversed(ascending)),
                [entry for entry in ascending if entry[0] is second] + [entry for entry in ascending if entry[0] is not second],
            ]
            for order in orders:
                placed: List[ScheduledActivity] = []
                valid = True
                for item, new_period in order:
                    placement = self._placement_strategy.place_at_slot(
                        item.teaching_block,
                        context,
                        rest + placed,
                        TimeSlot(day=first.day, period=new_period),
                        skip_group_gap_check=True,
                    )
                    if placement is None:
                        valid = False
                        break
                    placed.append(placement)
                if valid:
                    options.append(rest + placed)
                    break
        return options

    def _arrange_support_activities(
        self,
        activities: List[ScheduledActivity],
        context: GenerationContext,
    ) -> List[ScheduledActivity]:
        """Col·loca una activitat marcada com a suport dins l'interval de
        l'activitat principal, mantenint les mateixes comprovacions del motor.
        """
        pairs = context.configuration.get("support_pairs") or []
        if not pairs or not activities:
            return activities

        activities = list(activities)
        strategy = self._placement_strategy

        def find(key):
            subject, group, teacher = key
            return [
                item for item in activities
                if str((item.teaching_block.metadata or {}).get("subject") or "").strip().casefold() == str(subject).strip().casefold()
                and str(item.group_id or "").strip().casefold() == str(group).strip().casefold()
                and str(item.teacher_id or "").strip().casefold() == str(teacher).strip().casefold()
            ]

        for pair in pairs:
            mains = find(pair["main"])
            supports = find(pair["support"])
            for main in mains:
                main_start = main.start_timeslot.period
                main_end = main_start + main.duration
                for support in supports:
                    support_start = support.start_timeslot.period
                    support_end = support_start + support.duration
                    if main_start <= support_start and support_end <= main_end and main.day == support.day:
                        continue
                    if support.duration > main.duration:
                        continue
                    rest = [item for item in activities if item is not support]
                    placement = strategy.place_at_slot(
                        support.teaching_block,
                        context,
                        rest,
                        TimeSlot(day=main.day, period=main_start),
                    )
                    if placement is None:
                        continue
                    if placement.start_timeslot.period < main_start:
                        continue
                    if placement.start_timeslot.period + placement.duration > main_end:
                        continue
                    activities = [item for item in rest if item is not main] + [main, placement]
        return activities

    def _arrange_consecutive_pairs(
        self,
        activities: List[ScheduledActivity],
        context: GenerationContext,
    ) -> List[ScheduledActivity]:
        """Assignatures marcades com a "consecutives" (columna "Consecutiva
        amb" de l'Excel): les posa una justa darrere l'altra, desplaçant si cal
        les classes que hi ha pel mig, sempre amb les mateixes restriccions que
        la col·locació normal. No s'accepta si això afegeix forats als grups
        ni deixa 1Q/2Q sols enmig del dia."""
        pairs = context.configuration.get("consecutive_pairs") or []
        if not pairs or not activities:
            return activities

        activities = list(activities)

        def find(key):
            subject, group, teacher = key
            return [
                a for a in activities
                if (a.teaching_block.metadata or {}).get("subject") == subject
                and str(a.group_id or "").strip().casefold() == group.casefold()
                and str(a.teacher_id or "").strip().casefold() == teacher.casefold()
            ]

        for pair in pairs:
            firsts, seconds = find(pair["a"]), find(pair["b"])
            if not firsts or not seconds:
                continue
            if any(self._are_adjacent(x, y) for x in firsts for y in seconds):
                continue

            before = (
                self._quarter_violations(activities),
                self._group_gap_slots_total(activities),
                self._teacher_gap_slots_total(activities),
            )
            best = None
            for x in firsts:
                for y in seconds:
                    for first, second in ((x, y), (y, x)):
                        for trial in self._consecutive_options(first, second, activities, context):
                            after = (
                                self._quarter_violations(trial),
                                self._group_gap_slots_total(trial),
                                self._teacher_gap_slots_total(trial),
                            )
                            if after[0] <= before[0] and after[1] <= before[1]:
                                key = (after[1], after[2], after[0])
                                if best is None or key < best[0]:
                                    best = (key, trial)
            if best is not None:
                activities = best[1]

        return activities

    def _same_day_edge_options(
        self,
        activity: ScheduledActivity,
        activities: Sequence[ScheduledActivity],
        context: GenerationContext,
    ) -> List[List[ScheduledActivity]]:
        """Reordena el dia del grup perquè `activity` quedi a primera o a
        última hora: les classes que hi havia abans (o després) es desplacen
        tantes franges com dura, sense deixar cap forat nou. Cada classe
        moguda passa per les mateixes restriccions que `place()`."""
        groups = set(group_names(activity.group_id))
        day_items = [
            other for other in activities
            if other is not activity and other.day == activity.day and groups & set(group_names(other.group_id))
        ]
        start = activity.start_timeslot.period
        end = start + activity.duration
        duration = activity.duration
        options: List[List[ScheduledActivity]] = []

        before = [other for other in day_items if other.start_timeslot.period + other.duration <= start]
        after = [other for other in day_items if other.start_timeslot.period >= end]
        if len(before) + len(after) != len(day_items):
            return options  # alguna classe se solapa amb aquesta: no es toca

        first_start = min([item.start_timeslot.period for item in before] + [start])
        last_end = max([item.start_timeslot.period + item.duration for item in after] + [end])
        plans = []
        if before:
            plans.append((first_start, [(item, item.start_timeslot.period + duration) for item in before]))
        if after:
            plans.append((last_end - duration, [(item, item.start_timeslot.period - duration) for item in after]))

        for new_start, shifted in plans:
            movers = [activity] + [item for item, _ in shifted]
            if not all(self._is_quarter_movable(item) for item in movers):
                continue
            rest = [other for other in activities if all(other is not mover for mover in movers)]
            placed: List[ScheduledActivity] = []
            valid = True
            for item, new_period in [(activity, new_start)] + shifted:
                placement = self._placement_strategy.place_at_slot(
                    item.teaching_block,
                    context,
                    rest + placed,
                    TimeSlot(day=activity.day, period=new_period),
                    # Els estats intermedis poden tenir un forat transitori;
                    # el resultat final es comprova amb `metrics()` (cap forat nou).
                    skip_group_gap_check=True,
                )
                if placement is None:
                    valid = False
                    break
                placed.append(placement)
            if valid:
                options.append(rest + placed)
        return options

    def _align_quarter_pair_starts(
        self,
        activities: List[ScheduledActivity],
        context: GenerationContext,
    ) -> List[ScheduledActivity]:
        """Alinia les parelles 1Q/2Q del mateix grup al començament més
        primerenc, conservant les durades i passant totes les restriccions.
        """
        activities = list(activities)
        strategy = self._placement_strategy

        for first in [item for item in activities if self._quarter_of(item) == "1q"]:
            for second in [item for item in activities if self._quarter_of(item) == "2q"]:
                if first.day != second.day:
                    continue
                if not (self._parent_group_set(first) & self._parent_group_set(second)):
                    continue
                if first.start_timeslot.period == second.start_timeslot.period:
                    continue
                later = first if first.start_timeslot.period > second.start_timeslot.period else second
                earlier = second if later is first else first
                if not (self._is_quarter_movable(later)):
                    continue
                rest = [item for item in activities if item is not later]
                placement = strategy.place_at_slot(
                    later.teaching_block,
                    context,
                    rest,
                    TimeSlot(day=later.day, period=earlier.start_timeslot.period),
                )
                if placement is None:
                    continue
                trial = rest + [placement]
                if (
                    self._teacher_gap_slots_total(trial) <= self._teacher_gap_slots_total(activities)
                    and self._group_gap_slots_total(trial) <= self._group_gap_slots_total(activities)
                ):
                    activities = trial
        return activities

    def _arrange_quarter_activities(
        self,
        activities: List[ScheduledActivity],
        context: GenerationContext,
    ) -> List[ScheduledActivity]:
        """Dues passades sobre les activitats 1Q/2Q, sempre amb les MATEIXES
        restriccions que la col·locació normal i sense empitjorar els forats
        dels professors:
        1. Un 1Q o 2Q que queda sol (sense parella al seu grup) no pot quedar
           enmig de l'horari del grup: s'ha de moure a primera o última hora.
        2. Un 1Q i un 2Q del mateix professor, encara que siguin de grups
           diferents, comparteixen franja quan és possible."""
        if not context.configuration.get("arrange_quarter_activities", True) or not activities:
            return activities

        days = list(context.school_calendar.days)
        activities = list(activities)

        strategy = self._placement_strategy
        all_slots = [
            TimeSlot(day=day, period=period)
            for day in days
            for period in range(context.school_calendar.periods_per_day)
        ]

        def metrics(items: Sequence[ScheduledActivity]) -> tuple:
            return (
                self._quarter_violations(items),
                self._group_gap_slots_total(items),
                self._teacher_gap_slots_total(items),
            )

        # --- 1. Els 1Q/2Q sols, a primera o última hora.
        for _ in range(self._QUARTER_MAX_MOVES):
            misplaced = [a for a in self._misplaced_lone_quarters(activities) if self._is_quarter_movable(a)]
            if not misplaced:
                break
            before = metrics(activities)
            best = None
            for activity in misplaced:
                for trial in self._same_day_edge_options(activity, activities, context):
                    after = metrics(trial)
                    if after[0] < before[0] and after[1] <= before[1] and after[2] <= before[2]:
                        key = (after[2], after[1], False, activity.day, 0)
                        if best is None or key < best[0]:
                            best = (key, trial)
                others = [other for other in activities if other is not activity]
                for slot in all_slots:
                    if slot.day == activity.day and slot.period == activity.start_timeslot.period:
                        continue
                    placement = strategy.place_at_slot(activity.teaching_block, context, others, slot)
                    if placement is None or not strategy._is_group_day_edge(
                        activity.group_id, slot.day, slot, placement.duration, others
                    ):
                        continue
                    trial = others + [placement]
                    after = metrics(trial)
                    if after[0] < before[0] and after[1] <= before[1] and after[2] <= before[2]:
                        key = (after[2], after[1], slot.day != activity.day, slot.day, slot.period)
                        if best is None or key < best[0]:
                            best = (key, trial)
                if best is not None:
                    break
            if best is None:
                break
            activities = best[1]

        # --- 1b. Una parella 1Q/2Q de durada diferent ha d'acabar el dia del
        # grup (si no, un dels quadrimestres quedaria amb un forat enmig).
        for _ in range(self._QUARTER_MAX_MOVES):
            bad_pairs = self._misplaced_unequal_pairs(activities)
            if not bad_pairs:
                break
            before = metrics(activities)
            best = None
            for first, second in bad_pairs:
                for trial in self._pair_to_end_options(first, second, activities, context):
                    after = metrics(trial)
                    if after[0] < before[0] and after[1] <= before[1] and after[2] <= before[2]:
                        key = (after[2], after[1], first.day, 0)
                        if best is None or key < best[0]:
                            best = (key, trial)
                if not (self._is_quarter_movable(first) and self._is_quarter_movable(second)):
                    continue
                rest = [a for a in activities if a is not first and a is not second]
                for slot in all_slots:
                    moved_first = strategy.place_at_slot(first.teaching_block, context, rest, slot)
                    if moved_first is None:
                        continue
                    moved_second = strategy.place_at_slot(second.teaching_block, context, rest + [moved_first], slot)
                    if moved_second is None:
                        continue
                    trial = rest + [moved_first, moved_second]
                    after = metrics(trial)
                    if after[0] < before[0] and after[1] <= before[1] and after[2] <= before[2]:
                        key = (after[2], after[1], slot.day, slot.period)
                        if best is None or key < best[0]:
                            best = (key, trial)
                if best is not None:
                    break
            if best is None:
                break
            activities = best[1]

        # --- 2. 1Q i 2Q del mateix professor (grups diferents) a la mateixa franja.
        for _ in range(self._QUARTER_MAX_MOVES):
            before = metrics(activities)
            firsts = [a for a in activities if self._quarter_of(a) == "1q" and self._is_quarter_movable(a)]
            seconds = [a for a in activities if self._quarter_of(a) == "2q" and self._is_quarter_movable(a)]
            best = None
            for first in firsts:
                for second in seconds:
                    if first.duration != second.duration:
                        continue
                    if first.day == second.day and first.start_timeslot.period == second.start_timeslot.period:
                        continue
                    if not {name.casefold() for name in teacher_names(first.teacher_id)} & {
                        name.casefold() for name in teacher_names(second.teacher_id)
                    }:
                        continue
                    if self._parent_group_set(first) & self._parent_group_set(second):
                        continue  # el mateix grup ja s'aparella per grup
                    rest = [a for a in activities if a is not first and a is not second]
                    for slot in all_slots:
                        moved_first = strategy.place_at_slot(first.teaching_block, context, rest, slot)
                        if moved_first is None:
                            continue
                        moved_second = strategy.place_at_slot(second.teaching_block, context, rest + [moved_first], slot)
                        if moved_second is None:
                            continue
                        if not strategy._is_group_day_edge(first.group_id, slot.day, slot, first.duration, rest) or not (
                            strategy._is_group_day_edge(second.group_id, slot.day, slot, second.duration, rest)
                        ):
                            continue
                        trial = rest + [moved_first, moved_second]
                        after = metrics(trial)
                        if after[0] <= before[0] and after[1] <= before[1] and after[2] <= before[2]:
                            moved_distance = (slot.day != first.day) + (slot.day != second.day)
                            key = (after[2], after[1], after[0], moved_distance, slot.day, slot.period)
                            if best is None or key < best[0]:
                                best = (key, trial)
            if best is None:
                break
            activities = best[1]

        return self._arrange_shared_group_day_edges(activities, context)

    def _arrange_shared_group_day_edges(
        self,
        activities: List[ScheduledActivity],
        context: GenerationContext,
    ) -> List[ScheduledActivity]:
        if not activities:
            return activities

        strategy = self._placement_strategy
        activities = list(activities)

        def activity_group(item: ScheduledActivity):
            metadata = item.teaching_block.metadata or {}
            return item.group_id or metadata.get("group_id") or metadata.get("group")

        def is_class_activity(item: ScheduledActivity) -> bool:
            metadata = item.teaching_block.metadata or {}
            group_id = activity_group(item)
            return bool(
                group_id
                and not (item.metadata or {}).get("synthetic")
                and not metadata.get("synthetic")
                and not is_non_class_subject(metadata.get("subject"))
                and not is_non_lective_tutoria(metadata.get("subject"), group_id)
            )

        def is_shared_activity(item: ScheduledActivity) -> bool:
            return is_class_activity(item) and is_shared_gi_gp_group(activity_group(item))

        def intervals(items: Sequence[ScheduledActivity]) -> list[tuple]:
            result = []
            for item in items:
                if not is_class_activity(item):
                    continue
                result.append((
                    activity_group(item),
                    item.day,
                    item.start_timeslot.period,
                    item.duration,
                ))
            return result

        def edge_count(items: Sequence[ScheduledActivity]) -> int:
            all_items = (
                list(context.existing_scheduled_activities)
                + list(context.fixed_activities)
                + list(items)
            )
            return SchedulePreferencePolicy.shared_group_day_edge_violations(intervals(all_items))

        def options(shared: ScheduledActivity, companions: Sequence[ScheduledActivity]):
            cluster = [shared, *companions]
            cluster_ids = {id(item) for item in cluster}
            groups = set(group_names(activity_group(shared)))
            start = min(item.start_timeslot.period for item in cluster)
            end = max(item.start_timeslot.period + item.duration for item in cluster)
            day_items = [
                item
                for item in activities
                if id(item) not in cluster_ids
                and item.day == shared.day
                and groups.intersection(group_names(activity_group(item)))
                and is_class_activity(item)
            ]
            before = [
                item for item in day_items
                if item.start_timeslot.period + item.duration <= start
            ]
            after = [
                item for item in day_items
                if item.start_timeslot.period >= end
            ]
            if len(before) + len(after) != len(day_items):
                return []

            span = end - start
            plans = []
            if before:
                first_start = min([start] + [item.start_timeslot.period for item in before])
                plans.append((
                    [(item, item.start_timeslot.period + span) for item in before],
                    first_start,
                    True,
                ))
            if after:
                last_end = max([end] + [
                    item.start_timeslot.period + item.duration for item in after
                ])
                plans.append((
                    [(item, item.start_timeslot.period - span) for item in after],
                    last_end - span,
                    False,
                ))

            results = []
            for shifted, cluster_start, to_start in plans:
                movers = cluster + [item for item, _ in shifted]
                if not all(self._is_quarter_movable(item) for item in movers):
                    continue
                mover_ids = {id(item) for item in movers}
                rest = [item for item in activities if id(item) not in mover_ids]
                cluster_moves = [
                    (item, cluster_start + item.start_timeslot.period - start)
                    for item in cluster
                ]
                placement_order = (
                    cluster_moves + sorted(shifted, key=lambda pair: pair[1])
                    if to_start
                    else sorted(shifted, key=lambda pair: pair[1]) + cluster_moves
                )
                placed = []
                for item, period in placement_order:
                    placement = strategy.place_at_slot(
                        item.teaching_block,
                        context,
                        rest + placed,
                        TimeSlot(day=shared.day, period=period),
                        skip_group_gap_check=True,
                    )
                    if placement is None:
                        break
                    placed.append(placement)
                else:
                    results.append(rest + placed)
            return results

        for _ in range(self._REPAIR_MAX_MOVES):
            current_edge_count = edge_count(activities)
            if current_edge_count == 0:
                break
            before = (
                self._quarter_violations(activities),
                self._group_gap_slots_total(activities),
                self._teacher_gap_slots_total(activities),
                current_edge_count,
            )
            all_items = (
                list(context.existing_scheduled_activities)
                + list(context.fixed_activities)
                + activities
            )
            all_intervals = intervals(all_items)
            misplaced = [
                item for item in activities
                if is_shared_activity(item)
                and not is_shared_gi_gp_day_edge(
                    activity_group(item),
                    item.day,
                    item.start_timeslot.period,
                    item.duration,
                    all_intervals,
                )
            ]
            best = None
            for shared in misplaced:
                quarter = self._quarter_of(shared)
                companions = [
                    item for item in activities
                    if item is not shared
                    and quarter in {"1q", "2q"}
                    and self._quarter_of(item) in {"1q", "2q"}
                    and self._quarter_of(item) != quarter
                    and item.day == shared.day
                    and item.start_timeslot.period == shared.start_timeslot.period
                    and bool(
                        set(group_names(activity_group(item)))
                        & set(group_names(activity_group(shared)))
                    )
                ]
                for trial in options(shared, companions):
                    after = (
                        self._quarter_violations(trial),
                        self._group_gap_slots_total(trial),
                        self._teacher_gap_slots_total(trial),
                        edge_count(trial),
                    )
                    if (
                        after[0] <= before[0]
                        and after[1] <= before[1]
                        and after[2] <= before[2]
                        and after[3] < before[3]
                    ):
                        key = (after[3], after[2], after[1], shared.day, shared.start_timeslot.period)
                        if best is None or key < best[0]:
                            best = (key, trial)
            if best is None:
                break
            activities = best[1]

        return activities

    def _generate_for_ordering(
        self,
        ordering: Sequence[TeachingBlock],
        context: GenerationContext,
    ) -> tuple[List[ScheduledActivity], List[dict]]:
        scheduled_activities: List[ScheduledActivity] = []
        warnings: List[dict] = []
        # Recorda, per requeriment (mateixa assignatura+grup+professor
        # partida en diversos blocs), quins dies ja s'hi han fet servir,
        # perquè cap altre bloc germà hi torni a caure mentre hi hagi un
        # dia lliure alternatiu — és el mateix "Màx. dies per repartir"
        # que ja es prova d'honorar a _build_blocks_from_requirements,
        # però aquí cal repetir-ho perquè aquesta és la passada que
        # realment decideix l'horari final.
        used_days_by_requirement: dict[str, set] = {}
        placed_block_ids: set = set()
        pair_partners = context.configuration.get("pair_partners") or {}

        for block in ordering:
            if block.id in placed_block_ids:
                continue  # ja col·locat com a parella d'un bloc anterior
            requirement_id = (block.metadata or {}).get("requirement_id")
            excluded_days = used_days_by_requirement.get(requirement_id) if requirement_id else None

            if excluded_days:
                placement = self._placement_strategy.place(
                    block,
                    context,
                    scheduled_activities,
                    excluded_days=excluded_days,
                )
            else:
                placement = self._placement_strategy.place(
                    block,
                    context,
                    scheduled_activities,
                )

            if placement is None:
                placement = self._try_local_reorganization(
                    block,
                    context,
                    scheduled_activities,
                )

            if placement is None:
                placement = self._try_window_ejection(
                    block,
                    context,
                    scheduled_activities,
                )

            if placement is None and excluded_days:
                # Si no hi ha cap dia lliure diferent dels ja usats pels
                # germans, val més repetir dia que deixar el bloc sense
                # col·locar: es torna a intentar sense l'exclusió.
                placement = self._placement_strategy.place(block, context, scheduled_activities)

            if placement is not None and requirement_id:
                used_days_by_requirement.setdefault(requirement_id, set()).add(placement.day)

            if placement is None:
                metadata = block.metadata or {}

                label_parts = [
                    metadata.get("subject") or "",
                    metadata.get("teacher") or "",
                    metadata.get("group") or "",
                ]

                label = " · ".join(
                    part for part in label_parts if part
                )

                if not label:
                    label = f"bloc {block.id}"

                explain_failure = getattr(self._placement_strategy, "explain_failure", None)
                constraints = explain_failure(block, context, scheduled_activities) if callable(explain_failure) else []
                if not constraints:
                    constraints = ["No s'ha trobat cap franja vàlida per col·locar aquesta activitat."]

                warnings.append(
                    {
                        "id": metadata.get("assignment_id", zlib.crc32(str(block.id).encode("utf-8"))),
                        "label": f"No s'ha pogut col·locar {label}",
                        "subject": metadata.get("subject"),
                        "teacher": metadata.get("teacher"),
                        "group": metadata.get("group"),
                        "duration": block.duration_blocks or block.duration,
                        "reason": "No s'ha pogut col·locar.",
                        "constraints": constraints,
                    }
                )

            else:
                scheduled_activities.append(placement)
                placed_block_ids.add(block.id)
                # Les parelles (consecutives declarades, 1Q/2Q) s'enganxen
                # ara mateix: si esperessin el seu torn, altres classes
                # podrien ocupar la franja que s'ha deixat per a elles.
                place_partner = getattr(self._placement_strategy, "place_pair_partner", None)
                for _kind, partner in (pair_partners.get(block.id, []) if callable(place_partner) else []):
                    if partner.id in placed_block_ids:
                        continue
                    partner_requirement = (partner.metadata or {}).get("requirement_id")
                    partner_excluded = used_days_by_requirement.get(partner_requirement) if partner_requirement else None
                    partner_placement = place_partner(
                        partner, context, scheduled_activities, partner_excluded
                    )
                    if partner_placement is None:
                        continue
                    scheduled_activities.append(partner_placement)
                    placed_block_ids.add(partner.id)
                    if partner_requirement:
                        used_days_by_requirement.setdefault(partner_requirement, set()).add(partner_placement.day)

        return scheduled_activities, warnings

    def _bounded_backtracking_search(
        self,
        ordering: Sequence[TeachingBlock],
        context: GenerationContext,
    ) -> Optional[List[ScheduledActivity]]:
        """Cerca una col·locació completa explorant alternatives de franja
        fins a un límit fix d'estats, sempre amb les validacions del strategy."""
        strategy = self._placement_strategy
        place_at_slot = getattr(strategy, "place_at_slot", None)
        if not callable(place_at_slot):
            return None

        pair_partners = context.configuration.get("pair_partners") or {}
        place_pair_partner = getattr(strategy, "place_pair_partner", None)
        expected_block_ids = {block.id for block in ordering}
        best_schedule: Optional[List[ScheduledActivity]] = None
        best_rank: Optional[tuple] = None
        visited_states = 0

        def candidate_placements(
            block: TeachingBlock,
            scheduled: Sequence[ScheduledActivity],
            excluded_days: Optional[set],
            all_activities: Sequence[ScheduledActivity],
            activities_by_day: dict[int, list[ScheduledActivity]],
            group_activities_by_day: Optional[dict[int, list[ScheduledActivity]]],
            group_conflict_slots: Optional[set[tuple[int, int]]],
            teacher_conflict_slots: Optional[set[tuple[int, int]]],
            group_used_days: Optional[set[int]],
            assignment_used_days: Optional[set[int]],
        ) -> List[ScheduledActivity]:
            candidates: dict[tuple[int, int], ScheduledActivity] = {}

            metadata = block.metadata or {}
            has_special_placement = (
                bool(pair_partners.get(block.id))
                or quarter_suffix(metadata.get("subject")) is not None
                or quarter_suffix(metadata.get("group_id") or metadata.get("group")) is not None
            )
            if type(strategy) is not GreedyPlacementStrategy or has_special_placement:
                preferred = (
                    strategy.place(block, context, scheduled, excluded_days=excluded_days)
                    if excluded_days
                    else strategy.place(block, context, scheduled)
                )
            else:
                preferred = None
            if preferred is not None:
                candidates[(preferred.day, preferred.start_timeslot.period)] = preferred

            for day in context.school_calendar.days:
                if excluded_days and day in excluded_days:
                    continue
                for slot in context.school_calendar.periods_for_day(day):
                    key = (slot.day, slot.period)
                    if key not in candidates:
                        if type(strategy) is GreedyPlacementStrategy:
                            placement = place_at_slot(
                                block,
                                context,
                                scheduled,
                                slot,
                                skip_group_gap_check=True,
                                all_activities=all_activities,
                                activities_by_day=activities_by_day,
                                group_activities_by_day=group_activities_by_day,
                                group_overlap_prechecked=group_activities_by_day is not None,
                                group_conflict_slots=group_conflict_slots,
                                teacher_conflict_slots=teacher_conflict_slots,
                                group_used_days=group_used_days,
                                assignment_used_days=assignment_used_days,
                            )
                        else:
                            placement = place_at_slot(block, context, scheduled, slot)
                        if placement is not None:
                            candidates[key] = placement

            preferred_key = (
                (preferred.day, preferred.start_timeslot.period)
                if preferred is not None
                else None
            )
            remaining = [
                candidate
                for key, candidate in candidates.items()
                if key != preferred_key
            ]
            preference_key = getattr(strategy, "_slot_preference_key", None)
            if callable(preference_key):
                remaining.sort(
                    key=lambda candidate: preference_key(
                        block,
                        candidate.day,
                        candidate.start_timeslot,
                        all_activities,
                        context,
                    )
                )
            else:
                remaining.sort(
                    key=lambda candidate: (
                        candidate.day,
                        candidate.start_timeslot.period,
                    )
                )
            return ([preferred] if preferred is not None else []) + remaining

        def search(
            index: int,
            scheduled: List[ScheduledActivity],
            placed_ids: set,
            used_days_by_requirement: dict[str, set],
        ) -> Optional[List[ScheduledActivity]]:
            nonlocal best_schedule, best_rank, visited_states
            if visited_states >= self._BACKTRACKING_MAX_STATES:
                return None
            deadline = getattr(self, "_backtracking_deadline", None)
            if deadline is not None and time.perf_counter() >= deadline:
                visited_states = self._BACKTRACKING_MAX_STATES
                return None
            visited_states += 1

            if index >= len(ordering):
                if not expected_block_ids.issubset(placed_ids):
                    return None
                metrics = self._preference_metrics(scheduled, context)
                rank = self._activity_preference_rank(
                    metrics,
                    unplaced_activities=0,
                    ignores_preferred_days=not context.configuration.get("use_preferred_days", True),
                )
                if best_rank is None or rank < best_rank:
                    best_schedule = list(scheduled)
                    best_rank = rank
                if rank[:7] == (0, 0, 0, 0, 0, 0, 0):
                    return list(scheduled)
                return None

            block = ordering[index]
            if block.id in placed_ids:
                return search(index + 1, scheduled, placed_ids, used_days_by_requirement)

            requirement_id = (block.metadata or {}).get("requirement_id")
            excluded_days = (
                used_days_by_requirement.get(requirement_id)
                if requirement_id
                else None
            )
            all_activities = (
                list(context.existing_scheduled_activities)
                + list(context.fixed_activities)
                + list(scheduled)
            )
            activities_by_day: dict[int, list[ScheduledActivity]] = {}
            group_activities_by_day = None
            group_conflict_slots = None
            teacher_conflict_slots = None
            group_used_days = None
            assignment_used_days = None
            if type(strategy) is GreedyPlacementStrategy:
                for activity in all_activities:
                    activities_by_day.setdefault(activity.day, []).append(activity)
                group_activities_by_day = strategy._group_relevant_activities(
                    block, all_activities
                )
                group_used_days = {
                    activity.day
                    for activities in group_activities_by_day.values()
                    for activity in activities
                    if not strategy._is_synthetic_activity(activity)
                }
                group_conflict_slots = strategy._group_conflict_slots(
                    block, context, group_activities_by_day
                )
                teacher_conflict_slots = strategy._teacher_conflict_slots(
                    block, context, all_activities
                )
                requirement_id = (block.metadata or {}).get("requirement_id")
                if requirement_id:
                    assignment_used_days = {
                        activity.day
                        for activity in all_activities
                        if (activity.teaching_block.metadata or {}).get("requirement_id")
                        == requirement_id
                    }
            candidates = candidate_placements(
                block,
                scheduled,
                excluded_days,
                all_activities,
                activities_by_day,
                group_activities_by_day,
                group_conflict_slots,
                teacher_conflict_slots,
                group_used_days,
                assignment_used_days,
            )
            if not candidates and excluded_days:
                candidates = candidate_placements(
                    block,
                    scheduled,
                    None,
                    all_activities,
                    activities_by_day,
                    group_activities_by_day,
                    group_conflict_slots,
                    teacher_conflict_slots,
                    group_used_days,
                    assignment_used_days,
                )

            for placement in candidates:
                next_scheduled = scheduled + [placement]
                next_placed_ids = set(placed_ids)
                next_placed_ids.add(block.id)
                next_used_days = {
                    key: set(days)
                    for key, days in used_days_by_requirement.items()
                }
                if requirement_id:
                    next_used_days.setdefault(requirement_id, set()).add(placement.day)

                if callable(place_pair_partner):
                    for _kind, partner in pair_partners.get(block.id, []):
                        if partner.id in next_placed_ids:
                            continue
                        partner_requirement = (partner.metadata or {}).get("requirement_id")
                        partner_excluded_days = (
                            next_used_days.get(partner_requirement)
                            if partner_requirement
                            else None
                        )
                        partner_placement = place_pair_partner(
                            partner,
                            context,
                            next_scheduled,
                            partner_excluded_days,
                        )
                        if partner_placement is None:
                            continue
                        next_scheduled.append(partner_placement)
                        next_placed_ids.add(partner.id)
                        if partner_requirement:
                            next_used_days.setdefault(partner_requirement, set()).add(
                                partner_placement.day
                            )

                result = search(
                    index + 1,
                    next_scheduled,
                    next_placed_ids,
                    next_used_days,
                )
                if result is not None:
                    return result
                if visited_states >= self._BACKTRACKING_MAX_STATES:
                    break

            return None

        result = search(0, [], set(), {})
        return result if result is not None else best_schedule

    def _build_proposal(
        self,
        scheduled_activities: Sequence[ScheduledActivity],
        warnings: Sequence[str],
        generator_name: str,
        context: GenerationContext | None = None,
    ) -> ScheduleProposal:
        activities = [
            Activity(
                id=activity.teaching_block.metadata.get("assignment_id", index),
                teacher=activity.teacher_id or activity.teaching_block.metadata.get("teacher", ""),
                subject=activity.teaching_block.metadata.get("subject")
                or activity.teaching_block.metadata.get("subject_id")
                or activity.teaching_block.id,
                group=activity.group_id or activity.teaching_block.metadata.get("group", ""),
                room=activity.room_id or activity.teaching_block.metadata.get("room", ""),
                day=f"Day {activity.day}",
                start=f"Period {activity.start_timeslot.period}",
                duration=activity.duration,
                fixed=bool(getattr(activity.teaching_block, "fixed", False)),
            )
            for index, activity in enumerate(scheduled_activities, start=1)
        ]

        proposal_id = self._proposal_id(generator_name, scheduled_activities)
        return ScheduleProposal(
            id=proposal_id,
            activities=activities,
            warnings=list(warnings),
            metadata={"generator": generator_name, "scheduled_activities": list(scheduled_activities)},
        )

    def _proposal_id(self, generator_name: str, scheduled_activities: Sequence[ScheduledActivity]) -> str:
        signature = "|".join(
            f"{activity.teaching_block.id}:{activity.day}:{activity.start_timeslot.period}:{activity.duration}"
            for activity in scheduled_activities
        )
        digest = hashlib.sha1(f"{generator_name}|{signature}".encode("utf-8")).hexdigest()[:12]
        return f"proposal-{digest}"
