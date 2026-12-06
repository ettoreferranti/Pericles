"""Ground-truth law violations, block mode and duress (M3c; REQ-SOC-009, -015, -016, -017)."""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

import pericles
from pericles.core.buildings import Building, Ownership
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import (
    Construct,
    Craft,
    Deposit,
    Eat,
    Intent,
    StartAction,
    Take,
    Wait,
)
from pericles.core.inventory import Inventory
from pericles.core.laws import Law, amend, enact, learn, repeal
from pericles.core.nodes import Node
from pericles.core.state import Villager, WorldState
from pericles.core.violations import blocked, check_act

MakeWorld = Callable[..., WorldState]
ROWS = ("........", "........", "........", "........")
TAKE_NOT_MINE: dict[str, Any] = {
    "hook": "forbid",
    "action": "take",
    "scope": {"not_may_use": True},
}
SLOW_TAKE_TICKS = 15


def world(make_world: MakeWorld, *extra: Villager) -> WorldState:
    """Olu (o) owns the storehouse b0 at (2,1)-(4,2) with Pia (p), his partner; Tam (t) stands
    beside it at (1,1); a witness (w) stands at (5,1). Scripted villagers all."""
    people = [
        Villager("o", "Olu", Coord(5, 2), partner="p"),
        Villager("p", "Pia", Coord(4, 3), partner="o"),
        Villager("t", "Tam", Coord(1, 1)),
        Villager("w", "Wen", Coord(5, 1)),
        *extra,
    ]
    state = make_world(ROWS, people)
    state.buildings["b0"] = Building(
        "b0",
        "storehouse",
        Coord(2, 1),
        Ownership("personal", ("o",)),
        complete=True,
        storage=Inventory({"wood": 5, "berries": 5}),
    )
    state.next_building = 1
    return state


def draft(rule: dict[str, Any] | None = TAKE_NOT_MINE, **fields: Any) -> Law:
    base: dict[str, Any] = {
        "id": "",
        "version": 1,
        "text": "Leave the stores alone.",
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
    rule: dict[str, Any] | None = TAKE_NOT_MINE,
    config: EngineConfig | None = None,
    **fields: Any,
) -> Context:
    ctx = Context.build(registry, config or EngineConfig())
    by = fields.get("author", "villagers")
    assert enact(ctx, state, draft(rule, **fields), by, None, EventSink(0)) is None
    return ctx


def run(
    engine: Engine, state: WorldState, intents: Sequence[Intent], ticks: int = SLOW_TAKE_TICKS
) -> list[Event]:
    events = list(engine.step(state, intents)[1])
    for _ in range(ticks - 1):
        events += engine.step(state, [])[1]
    return events


def of(events: list[Event], kind: str) -> list[dict[str, Any]]:
    return [dict(event.data) for event in events if event.kind == kind]


@pytest.mark.req("REQ-SOC-009")
@pytest.mark.parametrize("witnessed", [True, False])
def test_take_from_other_store_violates(
    registry: Registry, make_world: MakeWorld, witnessed: bool
) -> None:
    """AC1/AC2: a slow take from a store one may not use emits law_violation when it completes,
    whether or not anyone saw it. A take from one's own or a partner's store emits nothing."""
    state = world(make_world)
    if not witnessed:
        state.villagers["w"].pos = Coord(0, 3)
    enacted(registry, state)
    engine = Engine(registry)
    events = run(engine, state, [Take("t", "b0", "wood", 2)])
    (found,) = of(events, "law_violation")
    assert sorted(found.pop("needs")) == ["cold", "fatigue", "hunger"]
    assert [found] == [
        {
            "actor": "t",
            "law_id": "law-1",
            "version": 1,
            "act": "take",
            "store": "b0",
            "item": "wood",
            "qty": 2,
            "dependents": {},
            "under_duress": False,
            "unaware": True,
        }
    ]
    assert not of(events, "attempted_violation")
    own = run(engine, state, [Take("o", "b0", "wood", 1)], 3)
    partner = run(engine, state, [Take("p", "b0", "wood", 1)], 3)
    assert of(own, "item_taken") and of(partner, "item_taken")
    assert not of(own + partner, "law_violation")


@pytest.mark.req("REQ-SOC-009")
def test_eat_from_store_counts_as_take(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: eating straight from a store one may not use breaks a take law; eating from one's own
    inventory does not, and a law on eating itself matches either."""
    state = world(make_world)
    state.villagers["t"].inventory.add(registry, "berries", 1)
    ctx = enacted(registry, state)
    engine = Engine(registry)
    stolen = run(engine, state, [Eat("t", "berries", 1, building="b0")], 1)
    assert [(v["act"], v["store"], v["item"], v["qty"]) for v in of(stolen, "law_violation")] == [
        ("eat", "b0", "berries", 1)
    ]
    assert state.buildings["b0"].storage.count("berries") == 4
    own = run(engine, state, [Eat("o", "berries", 1, building="b0")], 1)
    assert of(own, "ate") and not of(own, "law_violation")
    pocket = run(engine, state, [Eat("t", "berries", 1)], 1)
    assert of(pocket, "ate") and not of(pocket, "law_violation")
    assert (
        enact(
            ctx,
            state,
            draft({"hook": "forbid", "action": "eat", "scope": None}),
            "villagers",
            None,
            EventSink(1),
        )
        is None
    )
    both = run(engine, state, [Eat("w", "berries", 1, building="b0")], 1)
    assert sorted(v["law_id"] for v in of(both, "law_violation")) == ["law-1", "law-2"]
    state.villagers["t"].inventory.add(registry, "berries", 1)
    eaten = run(engine, state, [Eat("t", "berries", 1)], 1)
    assert [(v["law_id"], v["store"]) for v in of(eaten, "law_violation")] == [("law-2", None)]


@pytest.mark.req("REQ-SOC-009")
@pytest.mark.req("REQ-SOC-015")
def test_interrupted_take_is_attempt_not_violation(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-009 AC1 / REQ-SOC-015 AC4: a slow take stopped part-way emits attempted_violation
    (interrupted) for each law it would have broken, and no law_violation."""
    state = world(make_world)
    ctx = enacted(registry, state)
    assert (
        enact(ctx, state, draft({**TAKE_NOT_MINE, "scope": None}), "villagers", None, EventSink(0))
        is None
    )
    assert (
        enact(
            ctx,
            state,
            draft({"hook": "forbid", "action": "deposit", "scope": None}),
            "villagers",
            None,
            EventSink(0),
        )
        is None
    )
    engine = Engine(registry)
    events = run(engine, state, [Take("t", "b0", "wood", 1)], 4)
    events += run(engine, state, [Wait("t")], 1)
    assert of(events, "attempted_violation") == [
        {"actor": "t", "law_id": f"law-{n}", "version": 1, "act": "take", "reason": "interrupted"}
        for n in (1, 2)
    ]
    assert not of(events, "law_violation")
    assert state.buildings["b0"].storage.count("wood") == 5


@pytest.mark.req("REQ-SOC-016")
def test_duress_and_unaware_tags(registry: Registry, make_world: MakeWorld) -> None:
    """AC3 / REQ-SOC-017 AC3: under_duress when the actor's or a dependent's need is at
    duress_fraction x critical; unaware unless the actor knows the rule in force."""
    child = Villager("k", "Kit", Coord(0, 0), adult=False, parents=("t", "z"))
    other = Villager("x", "Xan", Coord(0, 2), adult=False, parents=("z",))
    state = world(make_world, child, other)
    ctx = enacted(registry, state)
    store = state.buildings["b0"]

    def tags(actor: str = "t") -> dict[str, Any]:
        sink = EventSink(0)
        assert check_act(ctx, state, actor, "take", store, "wood", 1, sink) == ["law-1"]
        (event,) = sink.events
        return dict(event.data)

    first = tags()
    assert first["under_duress"] is False and first["unaware"] is True
    assert set(first["dependents"]) == {"k"}
    assert first["dependents"]["k"] == {"needs": {}, "health": 100.0}
    state.villagers["t"].needs["hunger"] = 99.9
    assert tags()["under_duress"] is False
    state.villagers["t"].needs["hunger"] = 100.0
    again = tags()
    assert again["under_duress"] is True and again["needs"] == {"hunger": 100.0}
    state.villagers["t"].needs["hunger"] = 0.0
    state.villagers["x"].needs["hunger"] = 100.0
    assert tags()["under_duress"] is False  # not t's child
    state.villagers["k"].needs["hunger"] = 100.0
    state.villagers["k"].damage = 25.0
    fed = tags()
    assert fed["under_duress"] is True
    assert fed["dependents"]["k"] == {"needs": {"hunger": 100.0}, "health": 75.0}
    state.villagers["k"].needs["hunger"] = 0.0
    state.villagers["t"].partner = "w"
    state.villagers["w"].needs["cold"] = 100.0
    assert set(tags()["dependents"]) == {"k", "w"} and tags()["under_duress"] is True
    state.villagers["w"].needs["cold"] = 0.0
    half = Context.build(registry, EngineConfig(duress_fraction=0.5))
    state.villagers["t"].needs["fatigue"] = 50.0
    sink = EventSink(0)
    check_act(half, state, "t", "take", store, "wood", 1, sink)
    assert sink.events[0].data["under_duress"] is True

    learn(state, "t", "law-1", 1, "told", EventSink(0))
    assert tags()["unaware"] is False
    sink = EventSink(1)
    assert (
        amend(
            ctx,
            state,
            "law-1",
            {"penalty": {"kind": "fine", "items": {"wood": 1}, "beneficiary": "victim"}},
            "villagers",
            None,
            sink,
        )
        is None
    )
    assert tags()["unaware"] is False  # a changed penalty is not a changed rule
    assert amend(ctx, state, "law-1", {"text": "Same rule."}, "villagers", None, sink) is None
    assert tags()["unaware"] is False
    scoped = {"hook": "forbid", "action": "take", "scope": {"building_tag": "store"}}
    assert amend(ctx, state, "law-1", {"rule": scoped}, "villagers", None, sink) is None
    assert tags()["unaware"] is True
    learn(state, "t", "law-1", 4, "board", EventSink(0))
    assert tags()["unaware"] is False


@pytest.mark.req("REQ-SOC-009")
def test_no_law_means_no_events(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: with no laws, rule-less laws, repealed laws or non-matching rules, nothing is
    emitted."""
    state = world(make_world)
    ctx = Context.build(registry, EngineConfig())
    store = state.buildings["b0"]
    sink = EventSink(0)
    assert check_act(ctx, state, "t", "take", store, "wood", 1, sink) == []
    enacted(registry, state, None)
    enacted(registry, state, {"hook": "forbid", "action": "deposit", "scope": None})
    enacted(registry, state, {**TAKE_NOT_MINE, "scope": {"building_type": "house"}})
    enacted(registry, state, {**TAKE_NOT_MINE, "scope": {"building_tag": "home"}})
    enacted(registry, state, TAKE_NOT_MINE)
    assert repeal(ctx, state, "law-5", "villagers", None, EventSink(0)) is None
    assert check_act(ctx, state, "t", "take", store, "wood", 1, sink) == []
    assert not sink.events
    enacted(registry, state, {**TAKE_NOT_MINE, "scope": {"building_type": "storehouse"}})
    enacted(registry, state, {**TAKE_NOT_MINE, "scope": {"building_tag": "store"}})
    enacted(registry, state, {**TAKE_NOT_MINE, "scope": None})
    assert check_act(ctx, state, "t", "take", store, "wood", 1, sink) == ["law-6", "law-7", "law-8"]
    assert check_act(ctx, state, "o", "take", store, "wood", 1, sink) == ["law-6", "law-7", "law-8"]
    assert check_act(ctx, state, "t", "take", None, "wood", 1, EventSink(0)) == ["law-8"]


@pytest.mark.req("REQ-SOC-009")
def test_other_acts_are_checked_on_completion(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: deposit, gather, craft and build each emit law_violation when they complete."""
    state = world(make_world)
    state.nodes["n0"] = Node("n0", "berry_bush", Coord(0, 3), 10)
    state.villagers["t"].inventory.add(registry, "wood", 3)
    state.villagers["t"].skills["carpentry"] = 0.0
    state.buildings["b1"] = Building(
        "b1", "lumber_camp", Coord(0, 0), Ownership("communal"), complete=True
    )
    state.buildings["b2"] = Building(
        "b2", "palisade", Coord(7, 0), Ownership("communal"), delivered={"wood": 2}
    )
    state.next_building = 3
    ctx = Context.build(registry, EngineConfig())
    for action in ("deposit", "gather", "craft", "build"):
        assert (
            enact(
                ctx,
                state,
                draft({"hook": "forbid", "action": action, "scope": None}),
                "villagers",
                None,
                EventSink(0),
            )
            is None
        )
    engine = Engine(registry)
    deposited = run(engine, state, [Deposit("t", "b0", "wood", 1)], 1)
    assert [
        (v["act"], v["store"], v["item"], v["qty"]) for v in of(deposited, "law_violation")
    ] == [("deposit", "b0", "wood", 1)]
    state.villagers["t"].pos = Coord(0, 3)
    gathered = run(engine, state, [StartAction("t", "gather_berries", "n0")], 31)
    assert [(v["act"], v["store"], v["item"]) for v in of(gathered, "law_violation")] == [
        ("gather", None, "berries")
    ]
    assert of(gathered, "law_violation")[0]["qty"] == 3
    state.villagers["t"].pos = Coord(1, 0)
    crafted = run(engine, state, [Craft("t", "saw_planks", "b1")], 31)
    assert [(v["act"], v["store"], v["item"], v["qty"]) for v in of(crafted, "law_violation")] == [
        ("craft", "b1", "plank", 2)
    ]
    state.villagers["t"].pos = Coord(6, 0)
    built = run(engine, state, [Construct("t", "b2")], 21)
    assert [(v["act"], v["store"], v["item"]) for v in of(built, "law_violation")] == [
        ("build", "b2", "palisade")
    ]


@pytest.mark.req("REQ-SOC-015")
def test_block_mode_rejects_and_logs(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: an authority's block law rejects a matching intent as forbidden_by_law:<id>, logs
    attempted_violation (blocked), and starts no work; intents it does not match go through."""
    state = world(make_world)
    ctx = enacted(registry, state, author="authority", mode="block")
    engine = Engine(registry)
    events = list(
        engine.step(state, [Take("t", "b0", "wood", 1), Eat("w", "berries", 1, building="b0")])[1]
    )
    assert (
        sorted(d["reason"] for d in of(events, "intent_rejected")) == ["forbidden_by_law:law-1"] * 2
    )
    attempts = sorted(of(events, "attempted_violation"), key=lambda d: d["actor"])
    assert attempts == [
        {"actor": actor, "law_id": "law-1", "version": 1, "act": act, "reason": "blocked"}
        for actor, act in (("t", "take"), ("w", "eat"))
    ]
    assert not of(events, "take_started") and not of(events, "law_violation")
    assert state.villagers["t"].activity is None
    assert state.buildings["b0"].storage.count("wood") == 5
    own = list(engine.step(state, [Take("o", "b0", "wood", 1)])[1])
    assert of(own, "item_taken") and not of(own, "attempted_violation")
    assert blocked(ctx, state, Take("t", "b0", "wood", 1)) == "law-1"
    assert blocked(ctx, state, Take("o", "b0", "wood", 1)) is None
    assert blocked(ctx, state, Deposit("t", "b0", "wood", 1)) is None
    assert repeal(ctx, state, "law-1", "authority", None, EventSink(0)) is None
    assert blocked(ctx, state, Take("t", "b0", "wood", 1)) is None
    enacted(registry, state, None, author="authority", mode="block")
    assert blocked(ctx, state, Take("t", "b0", "wood", 1)) is None


@pytest.mark.req("REQ-SOC-015")
@pytest.mark.req("REQ-SOC-016")
@pytest.mark.parametrize("mode", ["by_villagers", "on_detection", "certain"])
def test_no_rejection_except_block(registry: Registry, make_world: MakeWorld, mode: str) -> None:
    """REQ-SOC-015 AC5 / REQ-SOC-016 AC1: under every other mode the same intent succeeds, and
    a starving actor is never refused because of a law."""
    state = world(make_world)
    state.villagers["t"].needs["hunger"] = 100.0
    enacted(registry, state, mode=mode)
    engine = Engine(registry)
    events = run(engine, state, [Take("t", "b0", "wood", 1)])
    assert not of(events, "intent_rejected") and not of(events, "attempted_violation")
    assert of(events, "item_taken") and of(events, "law_violation")[0]["under_duress"] is True


@pytest.mark.req("REQ-SOC-016")
def test_only_the_block_check_rejects_for_a_law() -> None:
    """AC1: the survival override is structural: the `forbidden_by_law` reason is defined in
    violations.py and the engine's block check is its one use."""
    root = Path(pericles.__file__).parent
    users = sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if "forbidden_by_law" in path.read_text(encoding="utf-8")
    )
    assert users == ["core/violations.py"]
