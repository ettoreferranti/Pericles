"""A meeting call reaches a villager in a rest after an LLM failure (intent mode): the ask is
made and the rest ends; a sleeper is not woken and the call is kept; plan mode is unchanged
(REQ-AGT-014)."""

import json
from collections.abc import Callable

import pytest
from test_intentmind_llm import (
    LAST_LLM,
    NOON,
    REST_TICKS,
    ana_in,
    intent_mind,
    of_kind,
    prepared,
    replies,
    view_of,
)
from test_meeting_soon import RESTING, invite, llm_world, mind_of

from pericles.agents.config import AgentConfig, ticks_for_hours
from pericles.agents.intentmind import IntentMind
from pericles.agents.planmind import Record
from pericles.core.content.registry import Registry
from pericles.core.life import SLEEP
from pericles.core.state import Activity, WorldState
from pericles.llm.fake import FakeBackend, FakeRule

MakeWorld = Callable[..., WorldState]
SOON = ticks_for_hours(1, AgentConfig().meeting_soon_hours)
GO_HOME = json.dumps({"kind": "go_home", "reason": "r"})


def rest_after_failure(registry: Registry, make_world: MakeWorld) -> tuple[IntentMind, WorldState]:
    """Ana, calm, asked at noon for a periodic re-plan, failing into a rest."""
    state = ana_in(make_world)
    mind = intent_mind(replies("not json"))
    mind.records["a"] = Record(planned_tick=0)  # the periodic re-plan is due
    prepared(mind, view_of(registry, state))
    assert mind.records["a"].rest_until == NOON + REST_TICKS
    return mind, state


@pytest.mark.req("REQ-AGT-014")
def test_meeting_soon_cuts_a_fallback_rest(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a meeting due within meeting_soon_hours is the LLM's, even inside the rest after an
    LLM failure: the villager is asked, and the rest ends."""
    mind, state = rest_after_failure(registry, make_world)
    state.tick = NOON + 5
    assert prepared(mind, view_of(registry, state)) == []  # no meeting: still resting
    invite(state, state.tick + SOON)
    events = prepared(mind, view_of(registry, state))
    assert of_kind(events, "plan_invalid"), "the LLM was asked"
    assert mind.records["a"].rest_until == state.tick + REST_TICKS  # a new failure, a new rest


@pytest.mark.req("REQ-AGT-014")
def test_meeting_soon_ends_the_rest_when_answered(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: the ask a meeting call makes ends the rest: an answer adopted leaves no rest."""
    state = ana_in(make_world)
    backend = FakeBackend([FakeRule(("not json",) * 3 + (GO_HOME,), kind="plan", villager="a")])
    mind = intent_mind(backend)
    mind.records["a"] = Record(planned_tick=0)
    prepared(mind, view_of(registry, state))
    assert mind.records["a"].rest_until == NOON + REST_TICKS
    state.tick = NOON + 5
    invite(state, state.tick + SOON)
    events = prepared(mind, view_of(registry, state))
    assert [c["kind"] for c in of_kind(events, "intent_chosen")] == ["go_home"]
    assert mind.records["a"].rest_until <= state.tick


@pytest.mark.req("REQ-AGT-014")
def test_meeting_soon_cuts_a_scorer_rest(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: in a rest where the scorer acts, a meeting call is still the LLM's."""
    state = ana_in(make_world)
    backend = replies(GO_HOME)
    mind = intent_mind(backend)
    mind.records["a"] = Record(planned_tick=LAST_LLM, rest_until=NOON + REST_TICKS)
    invite(state, NOON + SOON)
    events = prepared(mind, view_of(registry, state))
    assert len(backend.calls) == 1
    assert [c["kind"] for c in of_kind(events, "intent_chosen")] == ["go_home"]
    assert mind.records["a"].rest_until <= NOON


@pytest.mark.req("REQ-AGT-014")
def test_a_rest_still_holds_without_a_meeting(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: the rest still stops asks for any other LLM trigger (periodic here)."""
    state = ana_in(make_world)
    backend = replies(GO_HOME)
    mind = intent_mind(backend)
    mind.records["a"] = Record(planned_tick=0, rest_until=NOON + REST_TICKS)
    prepared(mind, view_of(registry, state))
    assert backend.calls == []


@pytest.mark.req("REQ-AGT-014")
def test_meeting_soon_does_not_wake_a_sleeper_and_is_kept(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: a sleeper in a rest is not asked; the call waits, and once they wake the next
    decision is asked with meeting_soon."""
    state = ana_in(make_world)
    backend = replies(GO_HOME)
    mind = intent_mind(backend)
    record = Record(planned_tick=LAST_LLM, rest_until=NOON + REST_TICKS)
    mind.records["a"] = record
    ana = state.villagers["a"]
    ana.activity = Activity(SLEEP, SLEEP, None, 0.0, 0.0, 0.0)
    invite(state, NOON + SOON)
    assert prepared(mind, view_of(registry, state)) == []
    assert backend.calls == [] and record.rest_until == NOON + REST_TICKS
    ana.activity = None
    state.tick = NOON + 1
    events = prepared(mind, view_of(registry, state))
    assert len(backend.calls) == 1
    assert [c["kind"] for c in of_kind(events, "intent_chosen")] == ["go_home"]


@pytest.mark.req("REQ-AGT-014")
def test_kept_meeting_soon_is_not_asked_while_asleep(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: a meeting_soon kept in `pending` from before the sleep does not wake a sleeper
    inside the rest either."""
    state = ana_in(make_world)
    backend = replies(GO_HOME)
    mind = intent_mind(backend)
    record = Record(planned_tick=LAST_LLM, rest_until=NOON + REST_TICKS, pending=["meeting_soon"])
    mind.records["a"] = record
    state.villagers["a"].activity = Activity(SLEEP, SLEEP, None, 0.0, 0.0, 0.0)
    invite(state, NOON + SOON)
    record.meetings_soon = ["meeting-1"]
    prepared(mind, view_of(registry, state))
    assert backend.calls == []
    assert record.pending == ["meeting_soon"]


@pytest.mark.req("REQ-AGT-014")
def test_plan_mode_meeting_soon_unchanged(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: in plan mode a villager in a fallback window is still not asked for a meeting."""
    controller, _, state, backend = llm_world(registry, make_world)
    state.tick = 1000
    invite(state, state.tick + 30)
    mind = mind_of(controller)
    mind.records["a"] = Record(
        plan=RESTING, planned_tick=state.tick, fallback_until=state.tick + 50
    )
    mind.prepare(controller.view(state), [state.villagers["a"]])
    assert backend.calls == []
    assert mind.records["a"].meetings_soon == []
