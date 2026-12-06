"""Taking from a store you may not use is slow and interruptible (M3b; REQ-SIM-008, REQ-SOC-011)."""

from collections.abc import Callable, Sequence

import pytest

from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import Intent, Sleep, Take, Wait
from pericles.core.state import Villager, WorldState

MakeWorld = Callable[..., WorldState]
ROWS = ("......", "......", "..~...")
MINUTES = 10  # EngineConfig.take_unowned_minutes, with one-minute ticks


def setup(make_world: MakeWorld, econ: Registry, owner: str = "a") -> tuple[WorldState, Building]:
    """Ana (1,0) and Bo (4,0) flank Ana's hut at (2,0), which holds 5 wood."""
    villagers = [Villager("a", "Ana", Coord(1, 0)), Villager("b", "Bo", Coord(4, 0))]
    state = make_world(ROWS, villagers)
    hut = Building("b0", "hut", Coord(2, 0), Ownership("personal", (owner,)), complete=True)
    hut.storage.add(econ, "wood", 5)
    state.buildings["b0"] = hut
    state.next_building = 1
    return state, hut


def kinds(events: Sequence[Event]) -> list[str]:
    return [e.kind for e in events]


def run(engine: Engine, state: WorldState, intents: Sequence[Intent], ticks: int) -> list[Event]:
    events = list(engine.step(state, intents)[1])
    for _ in range(ticks - 1):
        events += engine.step(state, [])[1]
    return events


@pytest.mark.req("REQ-SIM-008")
def test_take_from_usable_store_is_instant(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: a take from a store the villager may use is unchanged: it completes on the same tick."""
    state, hut = setup(make_world, econ)
    events = Engine(econ).step(state, [Take("a", "b0", "wood", 2)])[1]
    assert "item_taken" in kinds(events)
    assert "take_started" not in kinds(events)
    assert state.villagers["a"].activity is None
    assert hut.storage.items == {"wood": 3}


@pytest.mark.req("REQ-SOC-011")
def test_take_from_other_store_is_slow(econ: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-011 note (M3b §1): a take from another's store starts, moves nothing for
    `take_unowned_minutes`, then lands with `item_taken` and `take_unowned`."""
    state, hut = setup(make_world, econ)
    bo = state.villagers["b"]
    engine = Engine(econ)
    first = list(engine.step(state, [Take("b", "b0", "wood", 2)])[1])
    started = [dict(e.data) for e in first if e.kind == "take_started"]
    assert started == [{"actor": "b", "store": "b0", "item": "wood", "qty": 2, "owners": ["a"]}]
    assert bo.activity is not None and bo.activity.kind == "take"
    assert not bo.activity.reserved.totals()
    events = first + run(engine, state, [], MINUTES - 2)
    assert "item_taken" not in kinds(events)
    assert hut.storage.items == {"wood": 5} and bo.inventory.items == {}
    done = run(engine, state, [], 1)
    assert [k for k in kinds(done) if k.startswith(("item_", "take_"))] == [
        "item_taken",
        "take_unowned",
    ]
    assert hut.storage.items == {"wood": 3} and bo.inventory.items == {"wood": 2}
    assert bo.activity is None


@pytest.mark.req("REQ-SIM-008")
@pytest.mark.parametrize("interrupter", [Wait("b"), Sleep("b")])
def test_interrupted_slow_take_moves_nothing(
    econ: Registry, make_world: MakeWorld, interrupter: Intent
) -> None:
    """AC3: the actor's own new intent mid-take gives `work_interrupted`; nothing moves."""
    state, hut = setup(make_world, econ)
    engine = Engine(econ)
    run(engine, state, [Take("b", "b0", "wood", 2)], 3)
    events = list(engine.step(state, [interrupter])[1])
    interrupted = [dict(e.data) for e in events if e.kind == "work_interrupted"]
    assert [d["work"] for d in interrupted] == ["take"]
    assert interrupted[0]["cause"] == "actor"
    events += run(engine, state, [], MINUTES + 2)
    assert "item_taken" not in kinds(events) and "take_unowned" not in kinds(events)
    assert hut.storage.items == {"wood": 5} and state.villagers["b"].inventory.items == {}


@pytest.mark.req("REQ-SIM-008")
def test_death_mid_take_moves_nothing(econ: Registry, make_world: MakeWorld) -> None:
    """AC3: an engine interruption (death) mid-take also moves nothing."""
    state, hut = setup(make_world, econ)
    engine = Engine(econ)
    run(engine, state, [Take("b", "b0", "wood", 2)], 3)
    sink = EventSink(state.tick)
    engine.kill(state, "b", "test", sink)
    assert [e.data["work"] for e in sink.events if e.kind == "work_interrupted"] == ["take"]
    assert "item_taken" not in kinds(sink.events)
    assert hut.storage.items == {"wood": 5}


@pytest.mark.req("REQ-SIM-008")
def test_slow_take_fails_if_the_stock_went_meanwhile(econ: Registry, make_world: MakeWorld) -> None:
    """AC3: items are checked again on completion; a missing stock interrupts and moves nothing."""
    state, hut = setup(make_world, econ)
    engine = Engine(econ)
    run(engine, state, [Take("b", "b0", "wood", 2)], 3)
    hut.storage.remove("wood", 4)
    events = run(engine, state, [], MINUTES)
    reasons = [e.data["reason"] for e in events if e.kind == "work_interrupted"]
    assert reasons == ["missing_items"]
    assert "take_unowned" not in kinds(events)


@pytest.mark.req("REQ-SIM-008")
def test_partner_of_the_owner_takes_instantly(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: a current partner of an owner may use the store, so their take is instant."""
    state, hut = setup(make_world, econ)
    state.villagers["a"].partner = "b"
    state.villagers["b"].partner = "a"
    events = Engine(econ).step(state, [Take("b", "b0", "wood", 1)])[1]
    assert "item_taken" in kinds(events) and "take_started" not in kinds(events)
    assert "take_unowned" not in kinds(events)  # a partner may use the store: not a loss
    assert hut.storage.items == {"wood": 4}


@pytest.mark.req("REQ-SIM-008")
def test_ex_partner_take_is_slow_and_unowned(econ: Registry, make_world: MakeWorld) -> None:
    """AC3: once the couple has ended, the ex-partner may not use the store: the take is slow
    and, on completion, emits `take_unowned`."""
    state, hut = setup(make_world, econ)
    state.villagers["a"].partner = "b"
    state.villagers["b"].partner = "a"
    state.villagers["a"].partner = None
    state.villagers["b"].partner = None
    engine = Engine(econ)
    first = list(engine.step(state, [Take("b", "b0", "wood", 1)])[1])
    assert "take_started" in kinds(first) and "item_taken" not in kinds(first)
    events = first + run(engine, state, [], MINUTES - 1)
    assert "take_unowned" in kinds(events)
    assert hut.storage.items == {"wood": 4}
