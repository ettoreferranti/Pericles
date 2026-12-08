"""Penalties, detection and dialogue claims in core (M3c; REQ-SOC-014, -015, -017)."""

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from pericles.core import inspection, penalties
from pericles.core.buildings import Building, Ownership
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import (
    ClaimOutcome,
    Converse,
    InformLawOutcome,
    Intent,
    Take,
)
from pericles.core.inventory import Inventory
from pericles.core.laws import Law, Penalty, amend, enact, learn, repeal
from pericles.core.penalties import apply_penalty
from pericles.core.state import Villager, WorldState

MakeWorld = Callable[..., WorldState]
ROWS = ("........", "........", "........", "........")
TAKE_NOT_MINE: dict[str, Any] = {
    "hook": "forbid",
    "action": "take",
    "scope": {"not_may_use": True},
}
FINE_WOOD: dict[str, Any] = {"kind": "fine", "items": {"wood": 2}, "beneficiary": "victim"}
SLOW_TAKE_TICKS = 15
TAKE_TICKS = 10  # take_unowned_minutes at one minute a tick
FAR = EngineConfig(witness_radius=2, watch_radius=3)  # nobody is close enough to witness


def world(make_world: MakeWorld) -> WorldState:
    """Olu (o) owns the storehouse b0 at (2,1)-(4,2) with Pia (p), his partner; Tam (t) stands
    beside it at (1,1); a bystander (w) stands at (5,1). Scripted villagers all."""
    people = [
        Villager("o", "Olu", Coord(5, 2), partner="p"),
        Villager("p", "Pia", Coord(4, 3), partner="o"),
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
        storage=Inventory({"wood": 5, "berries": 5}),
    )
    state.next_building = 1
    return state


def law(mode: str, penalty: dict[str, Any] | None = FINE_WOOD, **fields: Any) -> Law:
    base: dict[str, Any] = {
        "id": "",
        "version": 1,
        "text": "Leave the stores alone.",
        "author": "villagers",
        "enacted_tick": 0,
        "mode": mode,
        "penalty": penalty,
        "rule": TAKE_NOT_MINE,
    }
    base.update(fields)
    return Law.from_dict(base)


def setup(
    registry: Registry,
    make_world: MakeWorld,
    mode: str,
    config: EngineConfig | None = None,
    penalty: dict[str, Any] | None = FINE_WOOD,
) -> tuple[Engine, WorldState]:
    state = world(make_world)
    engine = Engine(registry, config or EngineConfig(debug_invariants=True))
    assert enact(engine.context, state, law(mode, penalty), "villagers", None, EventSink(0)) is None
    return engine, state


def run(engine: Engine, state: WorldState, intents: list[Intent], ticks: int) -> list[Event]:
    events = list(engine.step(state, intents)[1])
    for _ in range(ticks - 1):
        events += engine.step(state, [])[1]
    return events


def steal(engine: Engine, state: WorldState) -> list[Event]:
    """Tam takes 2 wood from Olu's store, the slow way; the take completes in the last tick."""
    return run(engine, state, [Take("t", "b0", "wood", 2)], SLOW_TAKE_TICKS)


def steal_exactly(engine: Engine, state: WorldState) -> list[Event]:
    """The same, stopping at the tick the take completes."""
    return run(engine, state, [Take("t", "b0", "wood", 2)], TAKE_TICKS)


def of(events: list[Event], kind: str) -> list[dict[str, Any]]:
    return [dict(e.data) for e in events if e.kind == kind]


def claim(
    about: str,
    act: str = "took_from",
    victim: str | None = "o",
    law_id: str | None = None,
    accusation: bool = False,
) -> Converse:
    """Pia tells Olu something about someone."""
    outcome = ClaimOutcome(about, act, victim, law_id, accusation)
    return Converse("p", "o", "d-1", (outcome,))


@pytest.mark.req("REQ-SOC-015")
def test_by_villagers_applies_nothing(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: by_villagers records the violation and applies no penalty, however many saw it or
    claim it."""
    engine, state = setup(registry, make_world, "by_villagers")
    events = steal(engine, state)
    events += run(engine, state, [claim("t")], 1)
    assert of(events, "law_violation")
    assert not of(events, "penalty_applied") and not of(events, "law_notice")
    assert state.villagers["t"].inventory.count("wood") == 2
    assert not state.pending_detection


@pytest.mark.req("REQ-SOC-015")
@pytest.mark.req("REQ-SOC-014")
def test_on_detection_by_witness(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-015 AC2 / REQ-SOC-014 AC2: an awake adult who sees the act brings the fine, paid
    to the victim, in the tick of the act; the detection is consumed once."""
    engine, state = setup(registry, make_world, "on_detection")
    events = steal(engine, state)
    (found,) = of(events, "penalty_applied")
    assert found == {
        "target": "t",
        "law_id": "law-1",
        "kind": "fine",
        "items": {"wood": 2},
        "applied": {"wood": 2},
        "shortfall": {},
        "beneficiary": "victim",
        "cause": "seen",
    }
    assert state.villagers["t"].inventory.count("wood") == 0
    assert state.villagers["o"].inventory.count("wood") == 2
    assert not state.pending_detection
    assert not of(run(engine, state, [claim("t")], 1), "penalty_applied")


@pytest.mark.req("REQ-SOC-015")
def test_children_and_the_far_do_not_witness(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: only adults witness, and only within the witness radius."""
    engine, state = setup(registry, make_world, "on_detection")
    for vid in ("o", "p"):
        state.villagers[vid].adult = False
        state.villagers[vid].partner = None
    state.villagers["w"].pos = Coord(7, 3)  # an adult, but beyond the radius
    assert not of(steal(engine, state), "penalty_applied")
    assert len(state.pending_detection) == 1


@pytest.mark.req("REQ-SOC-015")
def test_on_detection_by_true_claim(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: unseen, the violation is penalised once a true claim names the violator and act,
    within the report window. A false claim, or a claim after the window, applies nothing."""
    engine, state = setup(registry, make_world, "on_detection", FAR)
    assert not of(steal(engine, state), "penalty_applied")
    (pending,) = state.pending_detection
    assert (pending.actor, pending.law_id, pending.version, pending.act, pending.victim) == (
        "t",
        "law-1",
        1,
        "take",
        "o",
    )
    assert pending.deadline == pending.tick + 24 * 60
    for false_claim in (
        claim("w"),  # not the violator
        claim("t", victim="w"),  # not the victim
        claim("t", act="broke_promise"),
        claim("t", act="broke_law", law_id="law-9"),
        claim("t", act="other"),
    ):
        assert not of(run(engine, state, [false_claim], 1), "penalty_applied")
    events = run(engine, state, [claim("t", accusation=True)], 1)
    (made,) = of(events, "claim_made")
    assert made == {
        "actor": "p",
        "listener": "o",
        "about": "t",
        "act": "took_from",
        "victim": "o",
        "law_id": None,
        "via": "accuse",
    }
    (found,) = of(events, "penalty_applied")
    assert (found["target"], found["cause"], found["applied"]) == ("t", "reported", {"wood": 2})
    assert not state.pending_detection


@pytest.mark.req("REQ-SOC-015")
def test_broke_law_claim_names_the_law(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a broke_law claim fires only with the violated law's id."""
    engine, state = setup(registry, make_world, "on_detection", FAR)
    steal(engine, state)
    assert not of(
        run(engine, state, [claim("t", "broke_law", None, "law-2")], 1), "penalty_applied"
    )
    events = run(engine, state, [claim("t", "broke_law", None, "law-1")], 1)
    assert len(of(events, "penalty_applied")) == 1


@pytest.mark.req("REQ-SOC-015")
def test_board_accusation_counts_and_late_claim_does_not(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: an accusation board post is a claim; one after the window applies nothing."""
    config = replace(FAR, report_window_hours=0.05)  # three ticks
    engine, state = setup(registry, make_world, "on_detection", config)
    steal_exactly(engine, state)
    (pending,) = state.pending_detection
    assert pending.deadline == pending.tick + 3
    sink = EventSink(state.tick)
    sink.emit("board_posted", actor="p", accusation=True, about="t", act="took_from", victim="o")
    sink.emit("board_posted", actor="p", accusation=False, about="t", act="took_from", victim="o")
    penalties.settle(engine.context, state, sink)
    (found,) = of(sink.events, "penalty_applied")
    assert found["cause"] == "reported"
    engine2, state2 = setup(registry, make_world, "on_detection", config)
    steal_exactly(engine2, state2)
    run(engine2, state2, [], 4)
    assert not state2.pending_detection
    assert not of(run(engine2, state2, [claim("t")], 1), "penalty_applied")


@pytest.mark.req("REQ-SOC-015")
def test_certain_applies_and_notifies_all(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: certain applies the penalty at once, unseen, and emits one public law_notice (the
    agents turn it into what every adult knows)."""
    engine, state = setup(registry, make_world, "certain", FAR)
    events = steal(engine, state)
    (notice,) = of(events, "law_notice")
    assert notice == {"law_id": "law-1", "actor": "t", "act": "take", "penalty": FINE_WOOD}
    (found,) = of(events, "penalty_applied")
    assert found["cause"] == "always" and found["applied"] == {"wood": 2}
    assert not state.pending_detection


@pytest.mark.req("REQ-SOC-014")
def test_fine_shortfall_recorded(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: a fine larger than what the target has applies what exists and records the
    shortfall; the village (no communal store) loses the items, and a dead target pays nothing."""
    engine, state = setup(registry, make_world, "by_villagers")
    ctx = engine.context
    state.villagers["t"].inventory.add(registry, "wood", 2)
    sink = EventSink(0)
    penalty = Penalty("fine", (("berries", 1), ("wood", 5)), "village")
    apply_penalty(ctx, state, "t", penalty, "law-1", "trial", None, sink)
    (found,) = of(sink.events, "penalty_applied")
    assert found["applied"] == {"wood": 2}
    assert found["shortfall"] == {"berries": 1, "wood": 3}
    assert found["beneficiary"] == "village" and found["cause"] == "trial"
    assert state.villagers["t"].inventory.count("wood") == 0
    assert of(sink.events, "penalty_items_removed") == [
        {"target": "t", "law_id": "law-1", "destroyed": {"wood": 2}}
    ]
    dead = EventSink(0)
    apply_penalty(ctx, state, "x", penalty, "law-1", "trial", None, dead)
    (found,) = of(dead.events, "penalty_applied")
    assert found["applied"] == {} and found["shortfall"] == {"berries": 1, "wood": 5}
    assert found["cause"] == "trial" and found["reason"] == "dead"


@pytest.mark.req("REQ-SOC-014")
def test_fine_draws_household_store(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: a fine takes what is carried, then owned stores, then a store shared with the
    partner, by id; communal stores are not drawn on."""
    engine, state = setup(registry, make_world, "by_villagers")
    state.villagers["p"].inventory.add(registry, "wood", 1)
    state.buildings["b1"] = Building(
        "b1",
        "storehouse",
        Coord(0, 3),
        Ownership("personal", ("p",)),
        complete=True,
        storage=Inventory({"wood": 1}),
    )
    state.buildings["b2"] = Building(
        "b2",
        "storehouse",
        Coord(6, 0),
        Ownership("communal"),
        complete=True,
        storage=Inventory({"wood": 9}),
    )
    sink = EventSink(0)
    penalty = Penalty("fine", (("wood", 5),), "victim")
    apply_penalty(engine.context, state, "p", penalty, "law-1", "trial", "w", sink)
    (found,) = of(sink.events, "penalty_applied")
    assert found["applied"] == {"wood": 5} and found["shortfall"] == {}
    assert state.villagers["p"].inventory.count("wood") == 0  # carried first
    assert state.buildings["b1"].storage.count("wood") == 0  # then the owned store
    assert state.buildings["b0"].storage.count("wood") == 2  # then the household store
    assert state.buildings["b2"].storage.count("wood") == 9
    assert state.villagers["w"].inventory.count("wood") == 5


@pytest.mark.req("REQ-SOC-023")
@pytest.mark.req("REQ-SOC-014")
def test_fine_drawn_from_a_store_is_not_a_loss(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-023 AC1 / REQ-SOC-014 AC4: wood a fine took from a store, the owner's own or one
    shared through the partner, is explained to every owner: inspecting later finds nothing
    missing, while a real theft after the fine is still found."""
    engine, state = setup(registry, make_world, "by_villagers")
    inspection.seed_views(state)
    sink = EventSink(0)
    penalty = Penalty("fine", (("wood", 3),), "village")
    apply_penalty(engine.context, state, "o", penalty, "law-1", "trial", None, sink)
    assert state.buildings["b0"].storage.count("wood") == 2
    state.tick = 10
    inspection.inspect_store(state, "o", state.buildings["b0"], sink)
    assert not of(sink.events, "loss_discovered")
    state.buildings["b0"].storage.remove("wood", 1)  # a theft nobody explains
    state.tick = 20
    inspection.inspect_store(state, "o", state.buildings["b0"], sink)
    (found,) = of(sink.events, "loss_discovered")
    assert found["items"] == {"wood": 1}


@pytest.mark.req("REQ-SOC-023")
@pytest.mark.req("REQ-SOC-014")
def test_fine_delivered_into_a_home_is_not_masked(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-023 AC1 / REQ-SOC-014 AC2: items a fine delivers into the victim's home store
    raise their view of it, so a theft of exactly those items is still found; a home that is not
    complete takes nothing."""
    engine, state = setup(registry, make_world, "by_villagers")
    state.buildings["h"] = Building(
        "h", "house", Coord(7, 0), Ownership("personal", ("w",)), complete=True
    )
    state.villagers["w"].home = "h"
    inspection.seed_views(state)
    state.villagers["w"].inventory.add(registry, "wood", 30)  # hands full: it goes to the home
    sink = EventSink(0)
    penalty = Penalty("fine", (("wood", 2),), "victim")
    apply_penalty(engine.context, state, "t", penalty, "law-1", "trial", "w", sink)
    state.villagers["t"].inventory.add(registry, "wood", 2)
    apply_penalty(engine.context, state, "t", penalty, "law-1", "trial", "w", sink)
    delivered = state.buildings["h"].storage.count("wood")
    assert delivered > 0
    state.buildings["h"].storage.remove("wood", delivered)  # stolen again before w looks
    state.tick = 10
    inspection.inspect_store(state, "w", state.buildings["h"], sink)
    (found,) = of(sink.events, "loss_discovered")
    assert found["items"] == {"wood": delivered}
    state.buildings["h"].complete = False
    state.villagers["t"].inventory.add(registry, "wood", 2)
    apply_penalty(engine.context, state, "t", penalty, "law-1", "trial", "w", sink)
    assert state.buildings["h"].storage.count("wood") == 0
    assert of(sink.events, "penalty_items_removed")[-1]["destroyed"] == {"wood": 2}


@pytest.mark.req("REQ-SOC-014")
def test_beneficiaries(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: items go to the victim (their home store once their hands are full), to the first
    communal store for the village, or out of the world for the authority; with no victim the
    victim's share goes to the village."""
    engine, state = setup(registry, make_world, "by_villagers")
    ctx = engine.context
    state.buildings["h"] = Building("h", "house", Coord(7, 0), Ownership("personal", ("w",)))
    state.buildings["h"].complete = True
    state.buildings["h"].storage = Inventory()
    state.villagers["w"].home = "h"
    state.villagers["w"].inventory.add(registry, "wood", 1)
    state.buildings["c0"] = Building(
        "c0", "storehouse", Coord(6, 3), Ownership("communal"), complete=True
    )
    state.villagers["t"].inventory.add(registry, "wood", 6)
    sink = EventSink(0)
    apply_penalty(
        ctx, state, "t", Penalty("fine", (("wood", 2),), "village"), "l", "trial", "w", sink
    )
    assert state.buildings["c0"].storage.count("wood") == 2
    apply_penalty(
        ctx, state, "t", Penalty("fine", (("wood", 2),), "victim"), "l", "trial", None, sink
    )
    assert state.buildings["c0"].storage.count("wood") == 4
    assert of(sink.events, "penalty_applied")[1]["beneficiary"] == "village"
    apply_penalty(
        ctx, state, "t", Penalty("confiscate", (("wood", 2),), "authority"), "l", "trial", "w", sink
    )
    assert state.buildings["c0"].storage.count("wood") == 4
    assert state.villagers["t"].inventory.count("wood") == 0
    assert of(sink.events, "penalty_items_removed")[-1]["destroyed"] == {"wood": 2}
    assert of(sink.events, "penalty_applied")[2]["kind"] == "confiscate"


@pytest.mark.req("REQ-SOC-015")
def test_penalty_uses_version_at_act(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: The version in force at the act decides the penalty, even if the law is amended or
    repealed before detection."""
    engine, state = setup(registry, make_world, "on_detection", FAR)
    ctx = engine.context
    steal(engine, state)
    state.villagers["t"].inventory.add(registry, "wood", 4)
    bigger = {"penalty": {"kind": "fine", "items": {"wood": 4}, "beneficiary": "victim"}}
    assert amend(ctx, state, "law-1", bigger, "villagers", None, EventSink(state.tick)) is None
    events = run(engine, state, [claim("t")], 1)
    (found,) = of(events, "penalty_applied")
    assert found["items"] == {"wood": 2}  # version 1's fine, not version 2's
    engine2, state2 = setup(registry, make_world, "on_detection", FAR)
    steal(engine2, state2)
    assert (
        repeal(engine2.context, state2, "law-1", "villagers", None, EventSink(state2.tick)) is None
    )
    events = run(engine2, state2, [claim("t")], 1)
    assert len(of(events, "penalty_applied")) == 1


@pytest.mark.req("REQ-SOC-017")
def test_inform_law_teaches_known_version(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a villager who knows a law and tells it teaches the listener that version, `told`;
    a speaker who does not know it teaches nothing."""
    engine, state = setup(registry, make_world, "by_villagers")
    inform = Converse("p", "o", "d-1", (InformLawOutcome("law-1"),))
    events = run(engine, state, [inform], 1)
    assert not of(events, "law_learned") and "o" not in state.law_knowledge
    learn(state, "p", "law-1", 1, "meeting", EventSink(0))
    events = run(engine, state, [inform], 1)
    assert of(events, "law_learned") == [
        {"villager": "o", "law_id": "law-1", "version": 1, "how": "told"}
    ]
    assert state.law_knowledge["o"] == {"law-1": 1}
    ghost = Converse("p", "o", "d-2", (InformLawOutcome("law-7"),))
    assert not of(run(engine, state, [ghost], 1), "law_learned")


def test_pending_detection_round_trips(registry: Registry, make_world: MakeWorld) -> None:
    """A pending detection survives a snapshot; one without the field loads empty."""
    engine, state = setup(registry, make_world, "on_detection", FAR)
    steal(engine, state)
    again = WorldState.from_dict(state.to_dict())
    assert again.pending_detection == state.pending_detection and again.pending_detection
    data = state.to_dict()
    del data["pending_detection"]
    assert WorldState.from_dict(data).pending_detection == []


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"report_window_hours": 0.0}, "report_window_hours"),
        ({"witness_radius": 0}, "witness_radius"),
        ({"witness_radius": 6, "watch_radius": 6}, "watch_radius"),
    ],
)
def test_bad_detection_settings_fail(kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        EngineConfig(**kwargs)


def test_report_window_default() -> None:
    assert EngineConfig().report_window_hours == 24.0


@pytest.mark.req("REQ-SOC-015")
def test_claim_naming_any_rightful_user_fires(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a true took_from claim may name any owner of the store or an owner's partner, not
    only the first owner; the beneficiary victim stays the first owner."""
    for who in ("p", "o2"):
        engine, state = setup(registry, make_world, "on_detection", FAR)
        state.buildings["b0"].ownership = Ownership("shared", ("o", "o2"))
        state.villagers["o2"] = Villager("o2", "Ona", Coord(7, 3))
        steal_exactly(engine, state)
        (pending,) = state.pending_detection
        assert pending.victim == "o"
        if who == "p":
            continue  # `p` is not an owner of this shared store; covered below
        events = run(engine, state, [claim("t", victim=who)], 1)
        assert len(of(events, "penalty_applied")) == 1
    engine, state = setup(registry, make_world, "on_detection", FAR)
    steal_exactly(engine, state)
    events = run(engine, state, [claim("t", victim="p")], 1)  # Olu's partner
    assert len(of(events, "penalty_applied")) == 1


@pytest.mark.req("REQ-SOC-015")
def test_board_accusation_names_the_law(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: an accusation board post with act broke_law fires with the violated law's id."""
    engine, state = setup(registry, make_world, "on_detection", FAR)
    steal_exactly(engine, state)
    for law_id in (None, "law-9"):
        sink = EventSink(state.tick)
        sink.emit(
            "board_posted", accusation=True, about="t", act="broke_law", victim=None, law_id=law_id
        )
        penalties.settle(engine.context, state, sink)
        assert not of(sink.events, "penalty_applied")
    sink = EventSink(state.tick)
    sink.emit(
        "board_posted", accusation=True, about="t", act="broke_law", victim=None, law_id="law-1"
    )
    penalties.settle(engine.context, state, sink)
    assert len(of(sink.events, "penalty_applied")) == 1


def test_post_carries_a_law_id() -> None:
    from pericles.core.intents import Post

    assert Post("a", "text", True, "t", "broke_law", None, "law-1").law_id == "law-1"
    assert Post("a", "text").law_id is None
