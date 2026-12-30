"""Quota laws: a villager's takes of an item in a day, counted, and a take past the limit a
violation (REQ-SOC-008 AC2, REQ-SOC-009 AC1)."""

from collections.abc import Callable, Sequence
from typing import Any

import pytest

from pericles.core.buildings import Building, Ownership
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import Intent, Take, Wait
from pericles.core.inventory import Inventory
from pericles.core.laws import Law, enact
from pericles.core.state import Villager, WorldState
from pericles.core.violations import check_act, quota_over

MakeWorld = Callable[..., WorldState]
ROWS = ("........", "........", "........", "........")
QUOTA: dict[str, Any] = {
    "hook": "quota",
    "action": "take",
    "item": "berries",
    "per_day": 5,
    "scope": None,
}
OWN_TAKE_TICKS = 3
SLOW_TAKE_TICKS = 15
TPD = EngineConfig().calendar.ticks_per_day


def world(make_world: MakeWorld) -> WorldState:
    """Olu (o) owns the storehouse b0 (berries and wood); Tam (t) stands beside it; Wen (w)
    watches from (5,1). Olu takes from his own store in 3 ticks, Tam in 15."""
    people = [
        Villager("o", "Olu", Coord(5, 2)),
        Villager("t", "Tam", Coord(1, 1)),
        Villager("w", "Wen", Coord(5, 1)),
    ]
    state = make_world(ROWS, people)
    state.buildings["b0"] = Building(
        "b0",
        "storehouse",
        Coord(2, 1),
        Ownership("personal", ("o",)),
        complete=True,
        storage=Inventory({"wood": 20, "berries": 20}),
    )
    state.buildings["b1"] = Building(
        "b1",
        "lumber_camp",
        Coord(6, 3),
        Ownership("communal"),
        complete=True,
        storage=Inventory({"berries": 20}),
    )
    state.next_building = 2
    return state


def law_of(rule: dict[str, Any] | None = QUOTA, **fields: Any) -> Law:
    base: dict[str, Any] = {
        "id": "",
        "version": 1,
        "text": "Take no more than your share.",
        "author": "villagers",
        "enacted_tick": 0,
        "mode": "by_villagers",
        "penalty": None,
        "rule": rule,
    }
    base.update(fields)
    return Law.from_dict(base)


def enacted(
    registry: Registry,
    state: WorldState,
    rule: dict[str, Any] | None = QUOTA,
    **fields: Any,
) -> Context:
    ctx = Context.build(registry, EngineConfig())
    by = fields.get("author", "villagers")
    assert enact(ctx, state, law_of(rule, **fields), by, None, EventSink(0)) is None
    return ctx


def run(engine: Engine, state: WorldState, intents: Sequence[Intent], ticks: int) -> list[Event]:
    events = list(engine.step(state, intents)[1])
    for _ in range(ticks - 1):
        events += engine.step(state, [])[1]
    return events


def of(events: list[Event], kind: str) -> list[dict[str, Any]]:
    return [dict(e.data) for e in events if e.kind == kind]


def own_take(engine: Engine, state: WorldState, qty: int, item: str = "berries") -> list[Event]:
    return run(engine, state, [Take("o", "b0", item, qty)], OWN_TAKE_TICKS)


@pytest.mark.req("REQ-SOC-008")
@pytest.mark.req("REQ-SOC-009")
def test_take_past_the_quota_is_a_violation(registry: Registry, make_world: MakeWorld) -> None:
    """SOC-008 AC2 / SOC-009 AC1: with 5 a day, takes of 3 and 2 are fine; a third of 1 emits
    law_violation with the needs, under_duress and unaware tags."""
    state = world(make_world)
    enacted(registry, state)
    engine = Engine(registry)
    first = own_take(engine, state, 3)
    second = own_take(engine, state, 2)
    assert of(first + second, "item_taken") and not of(first + second, "law_violation")
    assert state.quota_taken == {"o": {"law-1": [0, 5]}}
    events = own_take(engine, state, 1)
    (found,) = of(events, "law_violation")
    assert sorted(found.pop("needs")) == ["cold", "fatigue", "hunger"]
    assert found == {
        "actor": "o",
        "law_id": "law-1",
        "version": 1,
        "act": "take",
        "store": "b0",
        "item": "berries",
        "qty": 1,
        "dependents": {},
        "under_duress": False,
        "unaware": True,
    }
    assert of(events, "item_taken")
    assert state.quota_taken == {"o": {"law-1": [0, 6]}}


@pytest.mark.req("REQ-SOC-009")
def test_every_later_take_that_day_is_a_violation(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: once over the quota, each further take that day is a violation."""
    state = world(make_world)
    enacted(registry, state)
    engine = Engine(registry)
    own_take(engine, state, 6)
    events = own_take(engine, state, 1) + own_take(engine, state, 1)
    assert [v["qty"] for v in of(events, "law_violation")] == [1, 1]


@pytest.mark.req("REQ-SOC-008")
def test_quota_counts_per_day(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: the tally is a day's; the last tick of day 0 and the first of day 1 are different
    days, and the old day's count is gone."""
    state = world(make_world)
    ctx = enacted(registry, state)
    store = state.buildings["b0"]
    state.tick = TPD - 1
    sink = EventSink(state.tick)
    assert check_act(ctx, state, "o", "take", store, "berries", 5, sink) == []
    assert state.quota_taken == {"o": {"law-1": [0, 5]}}
    state.tick = TPD
    assert (
        quota_over(ctx, state, state.villagers["o"], state.laws["law-1"], store, "berries", 5)
        is False
    )
    assert check_act(ctx, state, "o", "take", store, "berries", 5, sink) == []
    assert state.quota_taken == {"o": {"law-1": [1, 5]}}
    assert check_act(ctx, state, "o", "take", store, "berries", 1, sink) == ["law-1"]
    assert state.quota_taken == {"o": {"law-1": [1, 6]}}


@pytest.mark.req("REQ-SOC-008")
def test_quota_over_is_judged_before_the_take(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: quota_over says whether `qty` more would go past per_day, from the tally so far;
    it counts nothing itself and only for that item, store and villager."""
    state = world(make_world)
    ctx = enacted(registry, state, {**QUOTA, "scope": {"building_type": "storehouse"}})
    law = state.laws["law-1"]
    olu, tam = state.villagers["o"], state.villagers["t"]
    b0, b1 = state.buildings["b0"], state.buildings["b1"]
    assert quota_over(ctx, state, olu, law, b0, "berries", 5) is False
    assert quota_over(ctx, state, olu, law, b0, "berries", 6) is True
    assert state.quota_taken == {}
    check_act(ctx, state, "o", "take", b0, "berries", 4, EventSink(0))
    assert quota_over(ctx, state, olu, law, b0, "berries", 1) is False
    assert quota_over(ctx, state, olu, law, b0, "berries", 2) is True
    assert quota_over(ctx, state, tam, law, b0, "berries", 5) is False
    assert quota_over(ctx, state, olu, law, b0, "wood", 99) is False
    assert quota_over(ctx, state, olu, law, b1, "berries", 99) is False
    assert quota_over(ctx, state, olu, law, None, "berries", 99) is False


@pytest.mark.req("REQ-SOC-008")
def test_quota_does_not_block_except_in_block_mode(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: a by_villagers quota lets the take happen; an authority's block-mode quota refuses
    the take that would go past it with forbidden_by_law and logs attempted_violation."""
    state = world(make_world)
    enacted(registry, state)
    engine = Engine(registry)
    events = own_take(engine, state, 8)
    assert of(events, "item_taken") and not of(events, "intent_rejected")
    assert of(events, "law_violation")

    other = world(make_world)
    enacted(registry, other, author="authority", mode="block")
    events = own_take(engine, other, 5)
    assert of(events, "item_taken") and not of(events, "law_violation")
    events = list(engine.step(other, [Take("o", "b0", "berries", 1)])[1])
    assert [d["reason"] for d in of(events, "intent_rejected")] == ["forbidden_by_law:law-1"]
    assert of(events, "attempted_violation") == [
        {"actor": "o", "law_id": "law-1", "version": 1, "act": "take", "reason": "blocked"}
    ]
    assert other.villagers["o"].activity is None
    assert other.quota_taken == {"o": {"law-1": [0, 5]}}
    assert other.buildings["b0"].storage.count("berries") == 15


@pytest.mark.req("REQ-SOC-008")
def test_quota_scope_and_item(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: another item, or a store outside the scope, does not count toward the quota."""
    state = world(make_world)
    enacted(registry, state, {**QUOTA, "scope": {"building_type": "storehouse"}})
    engine = Engine(registry)
    events = own_take(engine, state, 5, "wood")
    events += run(engine, state, [Take("o", "b1", "berries", 5)], 3)
    events += own_take(engine, state, 5)
    assert not of(events, "law_violation")
    assert state.quota_taken == {"o": {"law-1": [0, 5]}}
    assert not of(own_take(engine, state, 1, "wood"), "law_violation")
    assert of(own_take(engine, state, 1), "law_violation")


@pytest.mark.req("REQ-SOC-008")
def test_interrupted_take_over_quota_is_an_attempt(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: a slow take that would have gone over the quota, stopped part-way, takes nothing
    and counts nothing; it emits attempted_violation (interrupted), not law_violation."""
    state = world(make_world)
    enacted(registry, state)
    engine = Engine(registry)
    state.quota_taken = {"t": {"law-1": [0, 4]}}
    events = run(engine, state, [Take("t", "b0", "berries", 2)], 4)
    events += run(engine, state, [Wait("t")], 1)
    assert of(events, "attempted_violation") == [
        {"actor": "t", "law_id": "law-1", "version": 1, "act": "take", "reason": "interrupted"}
    ]
    assert not of(events, "law_violation") and not of(events, "item_taken")
    assert state.quota_taken == {"t": {"law-1": [0, 4]}}
    state.quota_taken = {"t": {"law-1": [0, 3]}}
    events = run(engine, state, [Take("t", "b0", "berries", 2)], 4)
    events += run(engine, state, [Wait("t")], 1)
    assert not of(events, "attempted_violation")


@pytest.mark.req("REQ-SOC-009")
def test_quota_penalty_follows_the_mode(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: an on_detection quota applies its penalty when a witness sees the take that goes
    over, as for a forbid law; the takes under the quota are not penalised."""
    state = world(make_world)
    fine = {"kind": "fine", "items": {"berries": 1}, "beneficiary": "victim"}
    enacted(registry, state, mode="on_detection", penalty=fine)
    state.villagers["o"].inventory.add(registry, "wood", 1)
    engine = Engine(registry)
    under = own_take(engine, state, 5)
    assert not of(under, "law_violation") and not of(under, "penalty_applied")
    over = own_take(engine, state, 1)
    assert of(over, "law_violation")
    assert of(over, "penalty_applied") or of(over, "law_notice") or state.pending_detection


@pytest.mark.req("REQ-SOC-008")
def test_quota_taken_round_trips_and_old_snapshots_load_empty(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: the tallies survive a snapshot; a snapshot without the key loads empty and an
    empty tally is not written."""
    state = world(make_world)
    assert "quota_taken" not in state.to_dict()
    assert WorldState.from_dict(state.to_dict()).quota_taken == {}
    state.quota_taken = {"t": {"law-2": [3, 4]}, "o": {"law-1": [3, 1]}}
    data = state.to_dict()
    assert data["quota_taken"] == {"o": {"law-1": [3, 1]}, "t": {"law-2": [3, 4]}}
    loaded = WorldState.from_dict(data)
    assert loaded.quota_taken == state.quota_taken
    assert loaded.digest() == state.digest()


@pytest.mark.req("REQ-SOC-008")
def test_a_tax_law_is_never_a_violation(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a tax law never matches as a violation, whatever the act."""
    state = world(make_world)
    enacted(
        registry,
        state,
        {"hook": "tax", "action": "gather", "pct": 10, "beneficiary": "village"},
    )
    engine = Engine(registry)
    events = own_take(engine, state, 5)
    assert not of(events, "law_violation")
    assert state.quota_taken == {}


@pytest.mark.req("REQ-SOC-008")
def test_each_quota_counts_its_own_takes(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a take counts toward every quota it falls under, skipping the ones it does not, and
    a scope on the villager (a store they may not use) is judged for the one who takes."""
    state = world(make_world)
    ctx = enacted(registry, state, {**QUOTA, "item": "wood", "per_day": 9})
    assert (
        enact(ctx, state, law_of({**QUOTA, "per_day": 3}), "villagers", None, EventSink(0)) is None
    )
    scoped = {**QUOTA, "item": "wood", "per_day": 1, "scope": {"not_may_use": True}}
    assert enact(ctx, state, law_of(scoped), "villagers", None, EventSink(0)) is None
    b0 = state.buildings["b0"]
    check_act(ctx, state, "o", "take", b0, "berries", 2, EventSink(0))
    check_act(ctx, state, "t", "take", b0, "wood", 2, EventSink(0))
    assert state.quota_taken == {
        "o": {"law-2": [0, 2]},
        "t": {"law-1": [0, 2], "law-3": [0, 2]},
    }
    olu, tam = state.villagers["o"], state.villagers["t"]
    assert quota_over(ctx, state, tam, state.laws["law-3"], b0, "wood", 1) is True
    assert quota_over(ctx, state, olu, state.laws["law-3"], b0, "wood", 99) is False
