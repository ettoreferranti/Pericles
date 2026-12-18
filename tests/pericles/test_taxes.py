"""Collecting a tax on gathering and crafting (REQ-SOC-008 AC3)."""

from collections.abc import Callable, Sequence
from typing import Any

import pytest

from pericles.core import offices
from pericles.core.buildings import Building, Ownership
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import Craft, Intent, StartAction
from pericles.core.inventory import Inventory
from pericles.core.laws import Law, enact
from pericles.core.nodes import Node
from pericles.core.offices import Office
from pericles.core.state import Villager, WorldState
from pericles.core.taxes import collect

MakeWorld = Callable[..., WorldState]
ROWS = ("........", "........", "........", "........")
GATHER_TICKS = 31


def world(
    make_world: MakeWorld, store_wood: int = 0, others: Sequence[Villager] = ()
) -> WorldState:
    """Tam (t) at (0,3) beside a berry bush n0, a communal storehouse s0 (the village store), a
    communal lumber camp lc and a communal bakery-less hall."""
    state = make_world(ROWS, [Villager("t", "Tam", Coord(0, 3)), *others])
    state.nodes["n0"] = Node("n0", "berry_bush", Coord(0, 3), 100)
    state.buildings["s0"] = Building(
        "s0",
        "storehouse",
        Coord(4, 0),
        Ownership("communal"),
        complete=True,
        storage=Inventory({"wood": store_wood} if store_wood else {}),
    )
    state.buildings["w1"] = Building(
        "w1", "lumber_camp", Coord(0, 0), Ownership("communal"), complete=True
    )
    state.next_building = 2
    return state


def tax_rule(**fields: Any) -> dict[str, Any]:
    rule: dict[str, Any] = {
        "hook": "tax",
        "action": "gather",
        "pct": 20,
        "beneficiary": "village",
    }
    rule.update(fields)
    return rule


def enacted(registry: Registry, state: WorldState, rule: dict[str, Any], **fields: Any) -> Context:
    ctx = Context.build(registry, EngineConfig())
    law = Law.from_dict(
        {
            "id": "",
            "version": 1,
            "text": "A share for the village.",
            "author": "villagers",
            "enacted_tick": 0,
            "mode": fields.pop("mode", "by_villagers"),
            "penalty": None,
            "rule": rule,
        }
    )
    assert enact(ctx, state, law, "villagers", None, EventSink(0)) is None
    return ctx


def run(engine: Engine, state: WorldState, intents: Sequence[Intent], ticks: int) -> list[Event]:
    events = list(engine.step(state, intents)[1])
    for _ in range(ticks - 1):
        events += engine.step(state, [])[1]
    return events


def of(events: list[Event], kind: str) -> list[dict[str, Any]]:
    return [dict(e.data) for e in events if e.kind == kind]


def pay(
    ctx: Context, state: WorldState, created: dict[str, int], act: str = "gather"
) -> list[Event]:
    """The payer t made `created` (already in their hands) by `act`; collect and return events."""
    for item, qty in created.items():
        state.villagers["t"].inventory.add(ctx.registry, item, qty)
    sink = EventSink(state.tick)
    collect(ctx, state, "t", act, None, created, sink)
    return list(sink.events)


@pytest.mark.req("REQ-SOC-008")
def test_gather_tax_moves_its_share_into_the_village_store(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: a 20% gather tax on 5 berries moves 1 into the storehouse; the payer keeps 4."""
    state = world(make_world)
    ctx = enacted(registry, state, tax_rule())
    events = pay(ctx, state, {"berries": 5})
    assert of(events, "tax_collected") == [
        {
            "law_id": "law-1",
            "version": 1,
            "payer": "t",
            "item": "berries",
            "qty": 1,
            "beneficiary": "village",
            "to": "s0",
            "carry": 0,
            "shortfall": 0,
        }
    ]
    assert state.buildings["s0"].storage.count("berries") == 1
    assert state.villagers["t"].inventory.count("berries") == 4
    assert state.tax_carry == {}


@pytest.mark.req("REQ-SOC-008")
def test_a_gather_through_the_engine_is_taxed(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a finished gather action pays its tax at the end of the work."""
    state = world(make_world)
    enacted(registry, state, tax_rule(pct=50))
    events = run(Engine(registry), state, [StartAction("t", "gather_berries", "n0")], GATHER_TICKS)
    assert [(e["qty"], e["carry"]) for e in of(events, "tax_collected")] == [(1, 50)]
    assert state.buildings["s0"].storage.count("berries") == 1
    assert state.villagers["t"].inventory.count("berries") == 2
    assert state.tax_carry == {"t": {"law-1": {"berries": 50}}}


@pytest.mark.req("REQ-SOC-008")
def test_fractions_carry_until_a_whole_item(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: at 10% three gathers of 3 berries move nothing and carry 30, 60, 90; the fourth
    carries 120, moves 1 and keeps 20."""
    state = world(make_world)
    ctx = enacted(registry, state, tax_rule(pct=10))
    seen = []
    for _ in range(4):
        (event,) = of(pay(ctx, state, {"berries": 3}), "tax_collected")
        seen.append((event["qty"], event["carry"]))
    assert seen == [(0, 30), (0, 60), (0, 90), (1, 20)]
    assert state.tax_carry == {"t": {"law-1": {"berries": 20}}}
    assert state.buildings["s0"].storage.count("berries") == 1


@pytest.mark.req("REQ-SOC-008")
def test_item_narrows_the_tax(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a berries tax takes nothing from wood and emits nothing."""
    state = world(make_world)
    ctx = enacted(registry, state, tax_rule(item="berries", pct=50))
    assert of(pay(ctx, state, {"wood": 4}), "tax_collected") == []
    assert state.villagers["t"].inventory.count("wood") == 4
    assert state.tax_carry == {}
    taxed = of(pay(ctx, state, {"berries": 4, "wood": 4}), "tax_collected")
    assert [(e["item"], e["qty"]) for e in taxed] == [("berries", 2)]


@pytest.mark.req("REQ-SOC-008")
def test_an_untaxed_action_emits_nothing(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a gather tax does not apply to a craft."""
    state = world(make_world)
    ctx = enacted(registry, state, tax_rule())
    assert of(pay(ctx, state, {"plank": 5}, act="craft"), "tax_collected") == []


@pytest.mark.req("REQ-SOC-008")
def test_craft_tax_scoped_to_its_workplace(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a craft tax scoped to the lumber camp takes half of the planks made there and
    nothing from a craft at the storehouse."""
    state = world(make_world)
    state.villagers["t"].pos = Coord(1, 0)
    state.villagers["t"].skills["carpentry"] = 0.0
    state.villagers["t"].inventory.add(registry, "wood", 3)
    enacted(
        registry,
        state,
        tax_rule(action="craft", pct=50, scope={"building_type": "lumber_camp"}),
    )
    engine = Engine(registry)
    events = run(engine, state, [Craft("t", "saw_planks", "w1")], GATHER_TICKS)
    assert [(e["item"], e["qty"], e["to"]) for e in of(events, "tax_collected")] == [
        ("plank", 1, "s0")
    ]
    assert state.villagers["t"].inventory.count("plank") == 1
    ctx = Context.build(registry, EngineConfig())
    sink = EventSink(0)
    collect(ctx, state, "t", "craft", state.buildings["s0"], {"plank": 2}, sink)
    assert sink.events == []


@pytest.mark.req("REQ-SOC-008")
def test_two_taxes_never_take_more_than_was_made(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: two 50% taxes on 3 berries take 1 (150 -> 1) and then 1 of the 2 still held, in law
    order; the payer is left with 1, never negative."""
    state = world(make_world)
    ctx = enacted(registry, state, tax_rule(pct=50))
    enacted(registry, state, tax_rule(pct=50))
    events = of(pay(ctx, state, {"berries": 3}), "tax_collected")
    assert [(e["law_id"], e["qty"], e["carry"]) for e in events] == [
        ("law-1", 1, 50),
        ("law-2", 1, 50),
    ]
    assert state.villagers["t"].inventory.count("berries") == 1
    ctx = Context.build(registry, EngineConfig())
    state.villagers["t"].inventory.remove("berries", 1)
    # 1 made, carries of 50 each: the first tax takes it, the second finds nothing left to take
    events = of(pay(ctx, state, {"berries": 1}), "tax_collected")
    assert [(e["qty"], e["carry"]) for e in events] == [(1, 0), (0, 100)]
    assert state.villagers["t"].inventory.count("berries") == 0


@pytest.mark.req("REQ-SOC-008")
def test_full_store_leaves_the_share_with_the_payer_as_shortfall(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: a store with no room takes nothing; the share stays with the payer as shortfall and
    the carry is not reduced for it."""
    state = world(make_world, store_wood=300)
    ctx = enacted(registry, state, tax_rule(pct=40))
    (event,) = of(pay(ctx, state, {"berries": 5}), "tax_collected")
    assert (event["qty"], event["to"], event["shortfall"], event["carry"]) == (0, "s0", 2, 200)
    assert state.villagers["t"].inventory.count("berries") == 5
    state.buildings["s0"].storage.remove("wood", 1)  # room for exactly one
    (event,) = of(pay(ctx, state, {"berries": 5}), "tax_collected")
    assert (event["qty"], event["shortfall"], event["carry"]) == (1, 3, 300)
    assert state.buildings["s0"].storage.count("berries") == 1


def office_world(
    registry: Registry, make_world: MakeWorld, seat_holder: bool
) -> tuple[Context, WorldState]:
    state = world(
        make_world, others=[Villager("h", "Hal", Coord(5, 3)), Villager("i", "Ian", Coord(6, 3))]
    )
    ctx = Context.build(registry, EngineConfig())
    draft = Office(id="", name="Reeve", duties="Keep the tax.", seats=2)
    assert offices.create(ctx, state, draft, None, EventSink(0)) is None
    if seat_holder:
        for vid in ("h", "i"):
            assert offices.seat(ctx, state, "office-1", vid, None, None, EventSink(0)) is None
    ctx = enacted(registry, state, tax_rule(beneficiary="office", office="office-1", pct=50))
    return ctx, state


@pytest.mark.req("REQ-SOC-008")
def test_office_tax_goes_to_the_first_holder_and_without_a_holder_is_shortfall(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: an office tax goes to the first holder's hands, then their home store when the hands
    are full; with no holder nothing moves and the whole share is shortfall."""
    ctx, state = office_world(registry, make_world, seat_holder=False)
    (event,) = of(pay(ctx, state, {"berries": 4}), "tax_collected")
    assert (event["qty"], event["to"], event["shortfall"], event["carry"]) == (0, None, 2, 200)
    assert state.villagers["t"].inventory.count("berries") == 4

    ctx, state = office_world(registry, make_world, seat_holder=True)
    (event,) = of(pay(ctx, state, {"berries": 4}), "tax_collected")
    assert (event["qty"], event["to"], event["beneficiary"], event["shortfall"]) == (
        2,
        "h",
        "office",
        0,
    )
    assert state.villagers["h"].inventory.count("berries") == 2
    assert state.villagers["i"].inventory.count("berries") == 0

    # full hands: what does not fit goes to their home store, and past that is shortfall
    state.villagers["h"].inventory.add(registry, "wood", 100)  # hands over the carry limit
    state.buildings["h0"] = Building(
        "h0", "storehouse", Coord(6, 0), Ownership("personal", ("h",)), complete=True
    )
    state.villagers["h"].home = "h0"
    (event,) = of(pay(ctx, state, {"berries": 4}), "tax_collected")
    assert (event["qty"], event["to"], event["shortfall"]) == (2, "h", 0)
    assert state.buildings["h0"].storage.count("berries") == 2
    state.buildings["h0"].complete = False
    (event,) = of(pay(ctx, state, {"berries": 4}), "tax_collected")
    assert (event["qty"], event["shortfall"]) == (0, 2)


@pytest.mark.req("REQ-SOC-008")
@pytest.mark.parametrize("mode", ["by_villagers", "on_detection", "certain"])
def test_tax_is_collected_in_every_mode_and_is_never_a_violation(
    registry: Registry, make_world: MakeWorld, mode: str
) -> None:
    """AC3: a tax is collected whatever the mode, with no law_violation and no penalty."""
    state = world(make_world)
    penalty = (
        {"kind": "fine", "items": {"wood": 1}, "beneficiary": "village"}
        if mode != "by_villagers"
        else None
    )
    ctx = Context.build(registry, EngineConfig())
    law = Law.from_dict(
        {
            "id": "",
            "version": 1,
            "text": "A share.",
            "author": "villagers",
            "enacted_tick": 0,
            "mode": mode,
            "penalty": penalty,
            "rule": tax_rule(),
        }
    )
    assert enact(ctx, state, law, "villagers", None, EventSink(0)) is None
    events = run(Engine(registry), state, [StartAction("t", "gather_berries", "n0")], GATHER_TICKS)
    assert [e["qty"] for e in of(events, "tax_collected")] == [0]
    assert of(events, "law_violation") == []
    assert of(events, "penalty_applied") == []
    assert state.pending_detection == []


@pytest.mark.req("REQ-SOC-008")
def test_max_pct_tax_on_food_leaves_the_rest(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a tax at max_tax_pct on 2 berries takes 1 and leaves the payer at least 1."""
    state = world(make_world)
    ctx = enacted(registry, state, tax_rule(pct=EngineConfig().max_tax_pct))
    (event,) = of(pay(ctx, state, {"berries": 2}), "tax_collected")
    assert event["qty"] == 1
    assert state.villagers["t"].inventory.count("berries") == 1


@pytest.mark.req("REQ-SOC-008")
def test_tax_carry_round_trips_and_old_snapshots_load_empty(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: the carry survives a snapshot; with no carry the key is absent, and a snapshot
    without it loads as empty."""
    state = world(make_world)
    assert "tax_carry" not in state.to_dict()
    ctx = enacted(registry, state, tax_rule(pct=10))
    pay(ctx, state, {"berries": 3})
    data = state.to_dict()
    assert data["tax_carry"] == {"t": {"law-1": {"berries": 30}}}
    assert WorldState.from_dict(data).tax_carry == {"t": {"law-1": {"berries": 30}}}
    del data["tax_carry"]
    assert WorldState.from_dict(data).tax_carry == {}
