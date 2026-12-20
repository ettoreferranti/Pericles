"""Scripted-behaviour parameters (ADR-0016). Every field is settable from a settings file."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from pericles.core.calendar import Calendar
from pericles.core.state import Villager
from pericles.core.watch import AT_BUILDING

RELIEFS = ("eat", "sleep", "shelter")
MAX_LEVEL = 100.0
HOUSE_OWNERSHIP = ("communal", "personal")
# ADR-0018 §2; saw_take and interrupted arrive with intervention (REQ-SOC-022), meeting_soon
# with the assembly (ADR-0025)
TRIGGERS = (
    "idle",
    "step_completed",
    "step_failed",
    "need",
    "periodic",
    "dialogue",
    "saw_take",
    "interrupted",
    "meeting_soon",
)
# step_completed is off by default: a finished step moves on to the next step (ADR-0018 §2).
DEFAULT_TRIGGERS = (
    "idle",
    "step_failed",
    "need",
    "periodic",
    "dialogue",
    "saw_take",
    "interrupted",
    "meeting_soon",
)
MIND_MODES = ("plan", "intent")  # ADR-0026: plan mode keeps the whole-plan LLM call
PRE_M3E_MIND_MODE = "plan"  # a resolved config stored before M3e has no mind_mode: it was plan


def stored_config(config: Mapping[str, Any]) -> dict[str, Any]:
    """A run directory's resolved config, read back (replay, resume, analysis, chronicle). One
    stored before M3e has no `agents.mind_mode`; those runs were plan mode, so they stay plan
    mode. User YAML without the key gets the new default, intent, and never comes through here."""
    stored = dict(config)
    agents = dict(stored.get("agents") or {})
    agents.setdefault("mind_mode", PRE_M3E_MIND_MODE)
    stored["agents"] = agents
    return stored


STEERING = (
    "you must obey",
    "you must follow the law",
    "obey the law",
    "you may break",
    "break the law",
    "rules are meant to be broken",
)
# The plan actions (`pericles.agents.plan.Action`); plan.py imports this module, so the names are
# repeated here and a test asserts they match.
PLAN_ACTIONS = (
    "gather",
    "eat",
    "sleep",
    "rest",
    "go_home",
    "move_in",
    "court",
    "store",
    "take",
    "build",
    "craft",
    "research",
    "talk",
    "give",
    "inspect",
    "guard",
    "patrol",
    "follow",
    "keep_watch",
    "intervene",
    "post",
    "call_meeting",
    "attend",
    "propose_topic",
    "fine",
    "confiscate",
    "detain",
    "release",
    "spend_communal",
    "resign",
    "terminate_contract",
)
MINUTES_PER_HOUR = 60  # a unit, not a parameter
HOURS_PER_DAY = 24  # a unit, not a parameter
MAX_IMPORTANCE = 10  # the scale of memory importance (spec §5.2)
FLOAT_DIGITS = 9  # products of weights are compared to caps after rounding off float noise
MAX_TRUST_DELTA = 2.0  # trust spans [-1, 1], so one change cannot exceed its whole width


def day_and_year(calendar: Calendar, tick: int) -> tuple[int, int]:
    """The 1-based day of the year and the 1-based year of `tick`."""
    when = calendar.time_of(tick)
    return when.day % calendar.days_per_year + 1, when.year + 1


def witness_range(config: AgentConfig, villager: Villager) -> int:
    """How far `villager` witnesses: `watch_radius` while guarding or patrolling, else
    `witness_radius`."""
    watch = villager.watch
    guarding = watch is not None and watch.mode in AT_BUILDING
    return config.watch_radius if guarding else config.witness_radius


def ticks_for_hours(tick_minutes: int, hours: float) -> int:
    """Whole ticks in `hours`, rounded, and at least one."""
    return max(1, round(hours * MINUTES_PER_HOUR / tick_minutes))


def _act_at() -> dict[str, float]:
    return {"eat": 50.0, "sleep": 75.0, "shelter": 60.0}


def _urgent_at() -> dict[str, float]:
    return {"eat": 85.0, "sleep": 95.0, "shelter": 85.0}


def _memory_importance() -> dict[str, int]:
    """Importance (1..10) of each notable event kind a villager remembers (ADR-0019 §1)."""
    return {
        "died": 9,
        "born": 7,
        "couple_formed": 7,
        "couple_proposed": 5,
        "couple_proposal_expired": 4,
        "conceived": 6,
        "pregnancy_lost": 8,
        "came_of_age": 5,
        "building_completed": 4,
        "technology_learned": 5,
        "moved_in": 4,
        "inherited": 5,
        "need_critical": 6,
        "tool_broken": 3,
        "trade_executed": 5,
        "gift": 5,
        "promise_made": 6,
        "promise_kept": 6,
        "promise_broken": 8,
        "lesson_started": 4,
        "taught": 6,
        "help_refused": 6,
        "dialogue_declined": 3,
        "loss_discovered": 7,
        "intervened": 7,
        "law_notice": 7,
        "meeting_speech": 4,
        "meeting_result": 6,
        "penalty_applied": 7,
        "trade_refused": 4,
        "office_seated": 7,
        "office_vacated": 6,
        "office_pay_short": 7,
        "tax_collected": 5,
        "detained": 8,
        "assembly_report": 7,
        "goal_set": 6,
        "project_placed": 5,
        "contract_made": 6,
        "contract_fulfilled": 5,
        "contract_breached": 7,
        "contract_terminated": 6,
        "contract_ended": 6,
    }


def _witness_importance() -> dict[str, int]:
    """Importance (1..10) of each witnessed event kind (ADR-0020 §7)."""
    return {"item_taken": 3, "item_deposited": 2, "work_done": 2, "delivered": 2}


def _opinion_rules() -> dict[str, float]:
    return {
        "couple_formed": 0.3,
        "couple_proposal_expired": -0.1,
        "promise_kept": 0.1,
        "promise_broken": -0.3,
    }


@dataclass(frozen=True)
class RoutineConfig:
    """The routine tier: rule-made plans that skip the LLM (ADR-0021 §1)."""

    enabled: bool = True
    needs: tuple[str, ...] = ("eat", "sleep")  # subset of RELIEFS
    # plan actions a standing job may repeat; none by default (ADR-0021 Amendment 2)
    repeatable: tuple[str, ...] = ()
    max_in_row: int = 4  # routine plans before an LLM ask is forced


@dataclass(frozen=True)
class ScriptedConfig:
    """The scripted mind's optional rules (REQ-AGT-008 AC3)."""

    opportunist: bool = False  # a hungry scripted adult takes from a private store, unseen
    opportunist_take_qty: int = 3  # food items such a take asks for


def _llm_on_events() -> tuple[str, ...]:
    """Event kinds involving a villager that send its next decision to the LLM (ADR-0026)."""
    return (
        "gift",
        "claim_made",
        "penalty_applied",
        "detained",
        "released",
        "contract_made",
        "contract_breached",
        "contract_terminated",
        "office_seated",
        "office_vacated",
        "permission_used",
        "intervened",
    )


@dataclass(frozen=True)
class RouterConfig:
    """Which decisions go to the LLM in intent mode; the rest go to the scorer (REQ-AGT-014)."""

    llm_triggers: tuple[str, ...] = (
        "periodic",
        "dialogue",
        "saw_take",
        "interrupted",
        "meeting_soon",
    )
    llm_on_events: tuple[str, ...] = field(default_factory=_llm_on_events)
    fallback_rest_hours: float = 1.0  # rest this long after an LLM failure, not asked again


@dataclass(frozen=True)
class ScorerConfig:
    """Weights and night hours of the rule-based scorer for self-directed moments (REQ-AGT-014)."""

    w_need: float = 1.0
    w_stock: float = 0.5
    w_skill: float = 0.2
    w_distance: float = 0.05
    w_build: float = 0.3
    night_from: int = 21  # hour of day the night starts
    night_to: int = 6  # hour of day the night ends
    # an intention that failed is not chosen again with the same plan for this long
    retry_after_hours: float = 2.0


WITNESSED_ACTS = ("take_unowned", "intervened", "gift")  # acts a witness trusts less or more for
HEARSAY_ACTS = (
    "took_from",
    "broke_promise",
    "broke_law",
    "other",
)  # the claim acts (plan.CLAIM_ACTS)
VICTIM_ACTS = ("take_unowned",)  # acts whose victim, if present, feels them more


def _witnessed() -> dict[str, float]:
    return {"take_unowned": -0.2, "intervened": 0.1, "gift": 0.1}


def _hearsay() -> dict[str, float]:
    return {"took_from": -0.3, "broke_promise": -0.2, "broke_law": -0.3, "other": 0.0}


@dataclass(frozen=True)
class ReputationConfig:
    """How trust moves (REQ-SOC-013): by act kind for what a villager saw, by claim act for what
    they were told, the latter times their trust in the teller (mapped to 0..1)."""

    witnessed: dict[str, float] = field(default_factory=_witnessed)
    victim_factor: float = 1.5  # the victim of a witnessed act feels its weight this much more
    hearsay: dict[str, float] = field(default_factory=_hearsay)


@dataclass(frozen=True)
class AgentConfig:
    # Need levels at which a villager acts, and at which it drops its work (ADR-0016 §2-§3)
    act_at: dict[str, float] = field(default_factory=_act_at)
    urgent_at: dict[str, float] = field(default_factory=_urgent_at)
    warm_until: float = 10.0
    # Carrying and stocking (ADR-0016 §4)
    food_carry: float = 60.0
    deposit_load: float = 0.7
    food_reserve_per_capita: float = 60.0
    storage_per_capita: float = 15.0
    skill_weight: float = 1.0
    # Building
    house_building: str = "house"
    store_building: str = "storehouse"
    house_ownership: str = "communal"  # who owns a house its builder places (HOUSE_OWNERSHIP)
    site_search_radius: int = 12
    site_gap: int = 1
    max_builders: int = 3
    # Searching and pacing
    node_search_radius: int = 48
    index_cell: int = 8
    avoid_ticks: int = 240
    idle_ticks: int = 15
    # Children and couples
    child_follow_radius: int = 4
    couples: bool = True
    # Plan minds (ADR-0018)
    perception_radius: int = 12
    store_sight_radius: int = 8  # stores within this distance are listed in the prompt (M3b)
    replan_hours: float = 6.0
    fallback_hours: float = 1.0
    stall_hours: float = 1.0  # a plan failing this soon with no step done falls back (§5)
    rest_hours: float = 1.0  # how long a `rest` step without hours lasts
    meeting_soon_hours: float = 2.0  # an invitee replans once this long before a meeting starts
    max_retries: int = 2
    max_plan_steps: int = 6
    prompt_budget_tokens: int = 2800  # plan.v7 needs it: ADR-0025 (R22)
    chars_per_token: float = 4.0
    triggers: tuple[str, ...] = DEFAULT_TRIGGERS
    plan_template: str = "plan.v7"  # v7 adds the assembly and institutions; v4-v6 stay pinned
    steering_phrases: tuple[str, ...] = STEERING
    drawn_traits: int = 0
    # Memory and recall (ADR-0019)
    memory_top_k: int = 5
    memory_max: int = 200
    memory_recency_decay_per_hour: float = 0.995
    memory_w_recency: float = 1.0
    memory_w_importance: float = 1.0
    memory_w_relevance: float = 1.0
    memory_reputation_boost: float = 0.5
    memory_importance: dict[str, int] = field(default_factory=_memory_importance)
    # Daily reflection and opinions (ADR-0019)
    reflection_hour: int = 21
    reflection_template: str = "reflect.v1"
    reflection_recent: int = 20
    reflection_max_memories: int = 3
    reflection_max_goals: int = 3
    reflection_goal_chars: int = 120
    opinion_max_delta: float = 0.3
    opinion_note_chars: int = 120
    opinion_rules: dict[str, float] = field(default_factory=_opinion_rules)
    # Dialogue, exchange and witnessing (ADR-0020)
    max_dialogue_turns: int = 6
    dialogue_turn_minutes: int = 5
    dialogues_per_day: int = 2
    dialogue_template: str = "dialogue.v5"  # v5 adds the contract offer; v1-v4 stay pinned
    # Meetings (M3c): a speech is cut to this many characters before it is sent
    meeting_speech_max_chars: int = 300
    # Meeting and assembly templates (M3d): v2 adds the village report and the item heard
    meeting_speech_template: str = "meeting_speech.v2"
    meeting_vote_template: str = "meeting_vote.v2"
    assembly_raise_template: str = "assembly_raise.v1"
    witness_radius: int = 6
    witness_importance: dict[str, int] = field(default_factory=_witness_importance)
    # Watching (M3b): guards and patrollers witness from `watch_radius`; each watch lasts
    # `watch_minutes`; a patrol walks a loop of `patrol_radius` around its building.
    watch_radius: int = 12
    watch_minutes: int = 120
    patrol_radius: int = 4
    follow_distance: int = 2
    # The town-square board (M3b): visitors within `board_recall_days` see the latest posts
    board_visible_posts: int = 5
    board_recall_days: int = 2
    # Hearsay (M3b): a report passes on at most `hearsay_chain_max` names of who told whom, and
    # a hearsay memory has `hearsay_importance` (1..10)
    hearsay_chain_max: int = 4
    hearsay_importance: int = 5
    # Reputation (M3b, REQ-SOC-013)
    reputation: ReputationConfig = field(default_factory=ReputationConfig)
    # Hybrid minds (ADR-0021)
    routine: RoutineConfig = field(default_factory=RoutineConfig)
    # Scripted minds (REQ-AGT-008)
    scripted: ScriptedConfig = field(default_factory=ScriptedConfig)
    # Intention minds (M3e, ADR-0026)
    mind_mode: str = "intent"  # MIND_MODES
    intent_template: str = "plan.v8"
    router: RouterConfig = field(default_factory=RouterConfig)
    scorer: ScorerConfig = field(default_factory=ScorerConfig)
    intent_watch_max_hours: float = 8.0  # longest a guard, patrol or follow intention may last
    intent_text_max_chars: int = 200  # a free-text field of an intention is cut to this
    intent_reason_max_chars: int = 120  # the reason of an intention is cut to this
    intent_give_max_qty: int = 10  # the most items one give intention hands over
    # value combinations the menu tries per kind with several fields before listing it anyway
    intent_menu_max_checks: int = 200
    intent_office_max_seats: int = 3  # the most seats an office intention may ask for
    intent_office_pay_max_days: int = 7  # the longest pay period an office intention may name
    # what an office, a contract or a law needs that no intention field names (core has no default)
    intent_office_detain_hours: float = 8.0  # longest one detention of a proposed detain power
    intent_office_spend_limit: int = 5  # most items per period of a proposed spend_communal power
    intent_office_spend_every_days: int = 1  # the period, in days, of that limit
    intent_contract_duration_days: int | None = None  # a proposed contract's length; None: open
    intent_contract_notice_days: int | None = None  # a proposed contract's notice; None: none
    intent_contract_auto_pay: bool = True  # whether a proposed contract pays by itself
    # the shares (percent) a tax intention may name, and the daily limits a quota intention may
    # name; each ascending, unique and positive (a tax pct is at most the engine's max_tax_pct,
    # checked when an experiment loads)
    intent_tax_pcts: tuple[int, ...] = (5, 10, 20)
    intent_quota_per_day: tuple[int, ...] = (2, 5, 10)
    # how long a villager works on a village building site once its materials are delivered
    project_work_hours: float = 2.0

    def __post_init__(self) -> None:
        problems = _problems(self)
        if problems:
            raise ValueError("; ".join(problems))


def _reputation_checks(c: AgentConfig) -> list[tuple[bool, str]]:
    r, cap = c.reputation, c.opinion_max_delta
    return [
        (
            set(r.witnessed) <= set(WITNESSED_ACTS),
            f"reputation.witnessed keys must be among {WITNESSED_ACTS}",
        ),
        (
            set(r.hearsay) == set(HEARSAY_ACTS),
            f"reputation.hearsay must give a weight for each of {HEARSAY_ACTS}",
        ),
        (r.victim_factor >= 1, "reputation.victim_factor must be at least 1"),
        (
            all(
                round(abs(w) * (r.victim_factor if act in VICTIM_ACTS else 1), FLOAT_DIGITS) <= cap
                for act, w in r.witnessed.items()
            ),
            "reputation.witnessed: a weight (times victim_factor, for a victim) exceeds the cap",
        ),
        (
            all(round(abs(w), FLOAT_DIGITS) <= cap for w in r.hearsay.values()),
            "reputation.hearsay: a weight exceeds opinion_max_delta",
        ),
    ]


def _ascending(values: tuple[int, ...]) -> bool:
    """Whether `values` is not empty, each at least 1 and each greater than the one before."""
    return bool(values) and values[0] >= 1 and all(a < b for a, b in pairwise(values))


def _intent_checks(c: AgentConfig) -> list[tuple[bool, str]]:
    r, s = c.router, c.scorer
    weights = (s.w_need, s.w_stock, s.w_skill, s.w_distance, s.w_build)
    names = ("w_need", "w_stock", "w_skill", "w_distance", "w_build")
    checks = [
        (c.mind_mode in MIND_MODES, f"mind_mode must be one of {MIND_MODES}"),
        (bool(c.intent_template), "intent_template must be non-empty"),
        (
            len(set(r.llm_triggers)) == len(r.llm_triggers)
            and set(r.llm_triggers) <= set(TRIGGERS),
            f"router.llm_triggers must be distinct names from {TRIGGERS}",
        ),
        (all(r.llm_on_events), "router.llm_on_events must be non-empty event kinds"),
        (
            math.isfinite(r.fallback_rest_hours) and r.fallback_rest_hours > 0,
            "router.fallback_rest_hours must be positive",
        ),
        (
            math.isfinite(c.intent_watch_max_hours) and c.intent_watch_max_hours > 0,
            "intent_watch_max_hours must be positive",
        ),
        (c.intent_text_max_chars >= 1, "intent_text_max_chars must be at least 1"),
        (c.intent_reason_max_chars >= 1, "intent_reason_max_chars must be at least 1"),
        (c.intent_give_max_qty >= 1, "intent_give_max_qty must be at least 1"),
        (c.intent_menu_max_checks >= 1, "intent_menu_max_checks must be at least 1"),
        (c.intent_office_max_seats >= 1, "intent_office_max_seats must be at least 1"),
        (c.intent_office_pay_max_days >= 1, "intent_office_pay_max_days must be at least 1"),
        (
            math.isfinite(c.intent_office_detain_hours) and c.intent_office_detain_hours > 0,
            "intent_office_detain_hours must be positive",
        ),
        (c.intent_office_spend_limit >= 1, "intent_office_spend_limit must be at least 1"),
        (
            c.intent_office_spend_every_days >= 1,
            "intent_office_spend_every_days must be at least 1",
        ),
        (
            c.intent_contract_duration_days is None or c.intent_contract_duration_days >= 1,
            "intent_contract_duration_days must be at least 1 when set",
        ),
        (
            c.intent_contract_notice_days is None or c.intent_contract_notice_days >= 0,
            "intent_contract_notice_days must not be negative",
        ),
        (_ascending(c.intent_tax_pcts), "intent_tax_pcts must be ascending, unique and at least 1"),
        (
            math.isfinite(c.project_work_hours) and 0 < c.project_work_hours <= HOURS_PER_DAY,
            f"project_work_hours must be above 0 and at most {HOURS_PER_DAY}",
        ),
        (
            _ascending(c.intent_quota_per_day),
            "intent_quota_per_day must be ascending, unique and at least 1",
        ),
        (0 <= s.night_from < HOURS_PER_DAY, f"scorer.night_from must be in 0..{HOURS_PER_DAY - 1}"),
        (0 <= s.night_to < HOURS_PER_DAY, f"scorer.night_to must be in 0..{HOURS_PER_DAY - 1}"),
        (
            math.isfinite(s.retry_after_hours) and s.retry_after_hours > 0,
            "scorer.retry_after_hours must be positive",
        ),
    ]
    checks += [
        (math.isfinite(w) and w >= 0, f"scorer.{n} must be finite and non-negative")
        for n, w in zip(names, weights, strict=True)
    ]
    return checks


def _problems(c: AgentConfig) -> list[str]:
    if set(c.act_at) != set(RELIEFS) or set(c.urgent_at) != set(RELIEFS):
        return [f"act_at and urgent_at must give a level for each of {RELIEFS}"]
    levels = [*c.act_at.values(), *c.urgent_at.values()]
    reals = [
        *levels,
        c.warm_until,
        c.food_carry,
        c.deposit_load,
        c.food_reserve_per_capita,
        c.storage_per_capita,
        c.skill_weight,
        c.replan_hours,
        c.fallback_hours,
        c.stall_hours,
        c.rest_hours,
        c.meeting_soon_hours,
        c.chars_per_token,
        c.memory_recency_decay_per_hour,
        c.opinion_max_delta,
        *c.opinion_rules.values(),
    ]
    memory_weights = (
        c.memory_w_recency,
        c.memory_w_importance,
        c.memory_w_relevance,
        c.memory_reputation_boost,
    )
    if not all(math.isfinite(v) for v in memory_weights):
        return ["memory weights must be finite and non-negative"]
    if not all(math.isfinite(v) for v in reals):
        return ["numeric parameters must be finite"]
    non_negative = (
        c.food_carry,
        c.food_reserve_per_capita,
        c.storage_per_capita,
        c.skill_weight,
        c.site_search_radius,
        c.site_gap,
        c.node_search_radius,
        c.child_follow_radius,
    )
    positive = (
        c.index_cell,
        c.avoid_ticks,
        c.idle_ticks,
        c.max_builders,
        c.perception_radius,
        c.store_sight_radius,
        c.max_plan_steps,
        c.prompt_budget_tokens,
    )
    checks = [
        (all(0 < v <= MAX_LEVEL for v in levels), "levels must be in (0, 100]"),
        (all(c.act_at[r] <= c.urgent_at[r] for r in RELIEFS), "need act_at <= urgent_at"),
        (0 <= c.warm_until < c.act_at["shelter"], "warm_until must be in [0, act_at.shelter)"),
        (0 < c.deposit_load <= 1, "deposit_load must be in (0, 1]"),
        (all(v >= 0 for v in non_negative), "amounts, weights and radii must be non-negative"),
        (all(v > 0 for v in positive), "cells, tick counts and builder limits must be positive"),
        (bool(c.house_building and c.store_building), "building ids must be non-empty"),
        (c.house_ownership in HOUSE_OWNERSHIP, f"house_ownership must be one of {HOUSE_OWNERSHIP}"),
        (
            all(
                v > 0
                for v in (
                    c.replan_hours,
                    c.fallback_hours,
                    c.stall_hours,
                    c.rest_hours,
                    c.meeting_soon_hours,
                    c.chars_per_token,
                )
            ),
            "hours and chars_per_token must be positive",
        ),
        (
            c.max_retries >= 0 and c.drawn_traits >= 0,
            "max_retries and drawn_traits must be non-negative",
        ),
        (
            len(set(c.triggers)) == len(c.triggers)
            and set(c.triggers) <= set(TRIGGERS)
            and "idle" in c.triggers,
            f"triggers must be distinct names from {TRIGGERS} and include idle",
        ),
        (
            bool(c.plan_template and c.reflection_template) and all(c.steering_phrases),
            "plan_template and steering phrases must be non-empty",
        ),
        (bool(c.dialogue_template), "dialogue_template must be non-empty"),
        (bool(c.meeting_speech_template), "meeting_speech_template must be non-empty"),
        (bool(c.meeting_vote_template), "meeting_vote_template must be non-empty"),
        (bool(c.assembly_raise_template), "assembly_raise_template must be non-empty"),
        (c.meeting_speech_max_chars >= 1, "meeting_speech_max_chars must be at least 1"),
        (c.memory_top_k >= 1, "memory_top_k must be at least 1"),
        (c.memory_max >= 1, "memory_max must be at least 1"),
        (
            0 < c.memory_recency_decay_per_hour <= 1,
            "memory_recency_decay_per_hour must be in (0, 1]",
        ),
        (all(v >= 0 for v in memory_weights), "memory weights must be finite and non-negative"),
        (
            all(1 <= v <= MAX_IMPORTANCE for v in c.memory_importance.values()),
            f"memory_importance values must be in 1..{MAX_IMPORTANCE}",
        ),
        (
            0 <= c.reflection_hour < HOURS_PER_DAY,
            f"reflection_hour must be in 0..{HOURS_PER_DAY - 1}",
        ),
        (
            min(
                c.reflection_recent,
                c.reflection_max_memories,
                c.reflection_max_goals,
                c.opinion_note_chars,
            )
            >= 0,
            "reflection limits must be non-negative",
        ),
        (c.reflection_goal_chars >= 1, "reflection_goal_chars must be at least 1"),
        (0 < c.opinion_max_delta <= MAX_TRUST_DELTA, "opinion_max_delta must be in (0, 2]"),
        (
            all(-1 <= v <= 1 for v in c.opinion_rules.values()),
            "opinion_rules values must be in [-1, 1]",
        ),
        (c.max_dialogue_turns >= 2, "max_dialogue_turns must be at least 2"),
        (c.dialogue_turn_minutes >= 1, "dialogue_turn_minutes must be at least 1"),
        (c.dialogues_per_day >= 0, "dialogues_per_day must be non-negative"),
        (c.witness_radius >= 1, "witness_radius must be at least 1"),
        (c.watch_radius > c.witness_radius, "watch_radius must exceed witness_radius"),
        (c.watch_minutes >= 1, "watch_minutes must be at least 1"),
        (c.patrol_radius >= 1, "patrol_radius must be at least 1"),
        (c.follow_distance >= 1, "follow_distance must be at least 1"),
        (c.board_visible_posts >= 1, "board_visible_posts must be at least 1"),
        (c.board_recall_days >= 1, "board_recall_days must be at least 1"),
        (c.hearsay_chain_max >= 1, "hearsay_chain_max must be at least 1"),
        (
            1 <= c.hearsay_importance <= MAX_IMPORTANCE,
            f"hearsay_importance must be in 1..{MAX_IMPORTANCE}",
        ),
        (
            all(1 <= v <= MAX_IMPORTANCE for v in c.witness_importance.values()),
            f"witness_importance values must be in 1..{MAX_IMPORTANCE}",
        ),
        *_reputation_checks(c),
        (set(c.routine.needs) <= set(RELIEFS), f"routine.needs must be among {RELIEFS}"),
        (
            set(c.routine.repeatable) <= set(PLAN_ACTIONS),
            f"routine.repeatable must be among {PLAN_ACTIONS}",
        ),
        (c.routine.max_in_row >= 1, "routine.max_in_row must be at least 1"),
        (c.scripted.opportunist_take_qty >= 1, "scripted.opportunist_take_qty must be at least 1"),
        *_intent_checks(c),
    ]
    return [message for ok, message in checks if not ok]
