import dataclasses
import math

import pytest

from pericles.agents.config import (
    RELIEFS,
    STEERING,
    TRIGGERS,
    AgentConfig,
    ReputationConfig,
    ticks_for_hours,
)


@pytest.mark.req("REQ-AGT-008")
def test_defaults_are_valid_and_cover_every_relief() -> None:
    """AC1: the scripted thresholds name a level for eating, sleeping and shelter."""
    config = AgentConfig()
    assert set(config.act_at) == set(RELIEFS) == set(config.urgent_at)
    assert all(config.act_at[r] <= config.urgent_at[r] for r in RELIEFS)


@pytest.mark.req("REQ-AGT-008")
@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"act_at": {"eat": 50.0, "sleep": 70.0}}, "act_at and urgent_at"),
        ({"urgent_at": {"eat": 40.0, "sleep": 90.0, "shelter": 80.0}}, "act_at <= urgent_at"),
        ({"act_at": {"eat": 0.0, "sleep": 70.0, "shelter": 60.0}}, "levels must be in (0, 100]"),
        ({"act_at": {"eat": 50.0, "sleep": 70.0, "shelter": float("nan")}}, "finite"),
        ({"warm_until": 70.0}, "warm_until"),
        ({"deposit_load": 0.0}, "deposit_load"),
        ({"deposit_load": 1.5}, "deposit_load"),
        ({"food_carry": -1.0}, "must be non-negative"),
        ({"food_reserve_per_capita": -1.0}, "must be non-negative"),
        ({"storage_per_capita": -1.0}, "must be non-negative"),
        ({"skill_weight": -1.0}, "must be non-negative"),
        ({"site_search_radius": -1}, "must be non-negative"),
        ({"site_gap": -1}, "must be non-negative"),
        ({"node_search_radius": -1}, "must be non-negative"),
        ({"child_follow_radius": -1}, "must be non-negative"),
        ({"index_cell": 0}, "must be positive"),
        ({"avoid_ticks": 0}, "must be positive"),
        ({"idle_ticks": 0}, "must be positive"),
        ({"max_builders": 0}, "must be positive"),
        ({"house_building": ""}, "building ids must be non-empty"),
        ({"store_building": ""}, "building ids must be non-empty"),
    ],
)
def test_bad_values_are_rejected(overrides: dict[str, object], message: str) -> None:
    """AC1: nonsensical scripted-behaviour parameters fail at construction."""
    with pytest.raises(ValueError, match=message.replace("(", r"\(").replace(")", r"\)")):
        dataclasses.replace(AgentConfig(), **overrides)  # type: ignore[arg-type]


def test_plan_mind_defaults() -> None:
    c = AgentConfig()
    assert (c.perception_radius, c.replan_hours, c.fallback_hours) == (12, 6.0, 1.0)
    assert c.store_sight_radius == 8
    assert (c.max_retries, c.max_plan_steps, c.prompt_budget_tokens) == (2, 6, 2800)
    assert (c.chars_per_token, c.plan_template, c.drawn_traits) == (4.0, "plan.v7", 0)
    assert TRIGGERS == (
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
    assert c.triggers == (
        "idle",
        "step_failed",
        "need",
        "periodic",
        "dialogue",
        "saw_take",
        "interrupted",
        "meeting_soon",
    )
    assert c.steering_phrases == STEERING
    assert (c.rest_hours, c.stall_hours) == (1.0, 1.0)
    assert "you must obey" in STEERING and "you may break" in STEERING


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("perception_radius", 0, "cells, tick counts and builder limits must be positive"),
        ("store_sight_radius", 0, "cells, tick counts and builder limits must be positive"),
        ("max_plan_steps", 0, "cells, tick counts and builder limits must be positive"),
        ("prompt_budget_tokens", 0, "cells, tick counts and builder limits must be positive"),
        ("replan_hours", 0.0, "hours and chars_per_token must be positive"),
        ("fallback_hours", -1.0, "hours and chars_per_token must be positive"),
        ("chars_per_token", 0.0, "hours and chars_per_token must be positive"),
        ("rest_hours", 0.0, "hours and chars_per_token must be positive"),
        ("stall_hours", -1.0, "hours and chars_per_token must be positive"),
        ("rest_hours", math.inf, "numeric parameters must be finite"),
        ("stall_hours", math.nan, "numeric parameters must be finite"),
        ("replan_hours", math.nan, "numeric parameters must be finite"),
        ("chars_per_token", math.inf, "numeric parameters must be finite"),
        ("max_retries", -1, "max_retries and drawn_traits must be non-negative"),
        ("drawn_traits", -1, "max_retries and drawn_traits must be non-negative"),
        ("triggers", ("need",), "triggers must be distinct names from"),
        ("triggers", ("idle", "idle"), "triggers must be distinct names from"),
        ("triggers", ("idle", "meeting"), "triggers must be distinct names from"),
        ("plan_template", "", "plan_template and steering phrases must be non-empty"),
        ("steering_phrases", ("ok", ""), "plan_template and steering phrases must be non-empty"),
    ],
)
def test_plan_mind_fields_are_checked(field: str, value: object, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        AgentConfig(**{field: value})  # type: ignore[arg-type]


def test_ticks_for_hours_rounds_and_is_at_least_one() -> None:
    assert ticks_for_hours(10, 6.0) == 36
    assert ticks_for_hours(10, 0.25) == 2  # 1.5 rounds to 2
    assert ticks_for_hours(60, 0.1) == 1


@pytest.mark.req("REQ-AGT-006")
@pytest.mark.req("REQ-AGT-007")
@pytest.mark.req("REQ-SOC-010")
def test_memory_and_reflection_defaults() -> None:
    """REQ-AGT-006 AC2, REQ-AGT-007 AC1, REQ-SOC-010 AC2: memory settings."""
    c = AgentConfig()
    assert (c.memory_top_k, c.memory_max, c.memory_recency_decay_per_hour) == (5, 200, 0.995)
    assert (c.memory_w_recency, c.memory_w_importance, c.memory_w_relevance) == (1.0, 1.0, 1.0)
    assert c.memory_reputation_boost == 0.5
    assert c.memory_importance == {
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
    assert (c.reflection_hour, c.reflection_template, c.reflection_recent) == (21, "reflect.v1", 20)
    assert (c.reflection_max_memories, c.reflection_max_goals) == (3, 3)
    assert (c.opinion_max_delta, c.opinion_note_chars) == (0.3, 120)
    assert c.reflection_goal_chars == 120
    assert c.opinion_rules == {
        "couple_formed": 0.3,
        "couple_proposal_expired": -0.1,
        "promise_kept": 0.1,
        "promise_broken": -0.3,
    }


@pytest.mark.req("REQ-AGT-006")
@pytest.mark.req("REQ-AGT-007")
@pytest.mark.req("REQ-SOC-010")
@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"memory_top_k": 0}, "memory_top_k must be at least 1"),
        ({"memory_max": 0}, "memory_max must be at least 1"),
        (
            {"memory_recency_decay_per_hour": 0.0},
            r"memory_recency_decay_per_hour must be in \(0, 1\]",
        ),
        (
            {"memory_recency_decay_per_hour": 1.5},
            r"memory_recency_decay_per_hour must be in \(0, 1\]",
        ),
        ({"memory_w_relevance": -1.0}, "memory weights must be finite and non-negative"),
        ({"memory_reputation_boost": math.nan}, "memory weights must be finite and non-negative"),
        ({"memory_importance": {"died": 11}}, "memory_importance values must be in 1..10"),
        ({"memory_importance": {"died": 0}}, "memory_importance values must be in 1..10"),
        ({"reflection_hour": 24}, "reflection_hour must be in 0..23"),
        ({"reflection_hour": -1}, "reflection_hour must be in 0..23"),
        ({"opinion_max_delta": 0.0}, r"opinion_max_delta must be in \(0, 2\]"),
        ({"opinion_max_delta": 2.5}, r"opinion_max_delta must be in \(0, 2\]"),
        ({"opinion_rules": {"died": 3.0}}, r"opinion_rules values must be in \[-1, 1\]"),
        ({"reflection_max_memories": -1}, "reflection limits must be non-negative"),
        ({"reflection_max_goals": -1}, "reflection limits must be non-negative"),
        ({"reflection_recent": -1}, "reflection limits must be non-negative"),
        ({"opinion_note_chars": -1}, "reflection limits must be non-negative"),
        ({"reflection_goal_chars": 0}, "reflection_goal_chars must be at least 1"),
        ({"reflection_template": ""}, "plan_template and steering phrases must be non-empty"),
    ],
)
def test_bad_memory_settings_fail(overrides: dict[str, object], message: str) -> None:
    """REQ-AGT-006 AC2, REQ-AGT-007 AC1, REQ-SOC-010 AC2: nonsensical settings fail by name."""
    with pytest.raises(ValueError, match=message):
        dataclasses.replace(AgentConfig(), **overrides)  # type: ignore[arg-type]


@pytest.mark.req("REQ-SOC-001")
@pytest.mark.req("REQ-SOC-011")
def test_dialogue_and_exchange_defaults() -> None:
    """REQ-SOC-001 AC1, REQ-SOC-011 AC1: dialogue, exchange and witnessing defaults (ADR-0020)."""
    c = AgentConfig()
    assert (c.max_dialogue_turns, c.dialogue_turn_minutes, c.dialogues_per_day) == (6, 5, 2)
    assert c.dialogue_template == "dialogue.v5"
    assert c.witness_radius == 6
    assert c.witness_importance == {
        "item_taken": 3,
        "item_deposited": 2,
        "work_done": 2,
        "delivered": 2,
    }
    assert c.triggers[:5] == ("idle", "step_failed", "need", "periodic", "dialogue")
    assert "dialogue" in TRIGGERS
    for kind, importance in {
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
    }.items():
        assert c.memory_importance[kind] == importance
    assert c.opinion_rules["promise_kept"] == 0.1
    assert c.opinion_rules["promise_broken"] == -0.3


@pytest.mark.req("REQ-SOC-001")
@pytest.mark.req("REQ-SOC-011")
@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"max_dialogue_turns": 1}, "max_dialogue_turns must be at least 2"),
        ({"dialogue_turn_minutes": 0}, "dialogue_turn_minutes must be at least 1"),
        ({"dialogues_per_day": -1}, "dialogues_per_day must be non-negative"),
        ({"witness_radius": 0}, "witness_radius must be at least 1"),
        ({"witness_importance": {"item_taken": 0}}, "witness_importance values must be in 1..10"),
        ({"witness_importance": {"item_taken": 11}}, "witness_importance values must be in 1..10"),
        ({"dialogue_template": ""}, "dialogue_template must be non-empty"),
    ],
)
def test_bad_dialogue_settings_fail(overrides: dict[str, object], message: str) -> None:
    """REQ-SOC-001 AC1, REQ-SOC-011 AC1: nonsensical dialogue settings fail by name."""
    with pytest.raises(ValueError, match=message):
        dataclasses.replace(AgentConfig(), **overrides)  # type: ignore[arg-type]


@pytest.mark.req("REQ-AGT-012")
def test_routine_defaults_and_validation() -> None:
    """AC1: routine defaults; its needs, repeatable actions and run length are checked."""
    from pericles.agents.config import PLAN_ACTIONS, RoutineConfig
    from pericles.agents.plan import ACTIONS

    assert PLAN_ACTIONS == ACTIONS
    r = AgentConfig().routine
    assert r == RoutineConfig(True, ("eat", "sleep"), (), 4)  # standing job off (Amendment 2)
    assert set(r.needs) <= set(RELIEFS)
    assert set(r.repeatable) <= set(ACTIONS)

    def bad(**changes: object) -> AgentConfig:
        return AgentConfig(routine=dataclasses.replace(r, **changes))  # type: ignore[arg-type]

    with pytest.raises(ValueError, match=r"routine\.needs"):
        bad(needs=("eat", "dance"))
    with pytest.raises(ValueError, match=r"routine\.repeatable"):
        bad(repeatable=("gather", "fly"))
    with pytest.raises(ValueError, match=r"routine\.max_in_row must be at least 1"):
        bad(max_in_row=0)
    assert bad(needs=(), repeatable=()).routine.needs == ()


@pytest.mark.req("REQ-SOC-005")
def test_meeting_speech_setting() -> None:
    """AC2: a meeting speech is cut to meeting_speech_max_chars (default 300, at least 1)."""
    assert AgentConfig().meeting_speech_max_chars == 300
    with pytest.raises(ValueError, match="meeting_speech_max_chars must be at least 1"):
        AgentConfig(meeting_speech_max_chars=0)


@pytest.mark.req("REQ-SOC-013")
def test_hearsay_weight_for_broke_law_is_validated() -> None:
    """AC1: hearsay gives broke_law a weight of -0.3, and the weight stays within the cap."""
    assert AgentConfig().reputation.hearsay["broke_law"] == -0.3
    heavy = {**ReputationConfig().hearsay, "broke_law": -0.5}
    with pytest.raises(
        ValueError, match=r"reputation\.hearsay: a weight exceeds opinion_max_delta"
    ):
        AgentConfig(reputation=ReputationConfig(hearsay=heavy))
