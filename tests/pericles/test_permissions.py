"""Permissions in core: fines, confiscation, detention and spending from the village store, held
only while seated, with the analyst's abuse flag (REQ-SOC-020, REQ-SOC-014)."""

from collections.abc import Callable, Sequence
from typing import Any

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.memories import notable
from pericles.agents.social import Social
from pericles.core import laws, lifecycle, offices, permissions
from pericles.core.buildings import Building, Ownership
from pericles.core.calendar import Calendar, Season
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import (
    Confiscate,
    Detain,
    Eat,
    Fine,
    Intent,
    MoveTo,
    Release,
    SpendCommunal,
    Wait,
)
from pericles.core.inventory import Inventory
from pericles.core.laws import Law, Rule
from pericles.core.offices import Office, Permission
from pericles.core.state import Villager, WorldState
from pericles.core.violations import check_act

MakeWorld = Callable[..., WorldState]
# 30-minute ticks, 8 a day: an hour is 2 ticks
DAYS = Calendar(
    seasons=(Season("year", 100),),
    tick_minutes=30,
    day_minutes=240,
    sunrise_minute=0,
    sunset_minute=240,
)
DAY = DAYS.ticks_per_day
ROWS = tuple("." * 16 for _ in range(6))
GUARD = Office(
    id="",
    name="Guard",
    duties="Keep the peace.",
    permissions=(
        Permission("fine"),
        Permission("confiscate"),
        Permission("detain", max_hours=3.0),
        Permission("spend_communal", item="berries", limit=5, every_days=1),
    ),
)


def of(events: Sequence[Event], kind: str) -> list[dict[str, Any]]:
    return [dict(e.data) for e in events if e.kind == kind]


def engine(registry: Registry, **cfg: Any) -> Engine:
    return Engine(registry, EngineConfig(calendar=DAYS, report_window_hours=4.0, **cfg))


def village(make_world: MakeWorld, berries: int = 20) -> WorldState:
    """Adults a (the guard), b and c; a complete communal storehouse s0 at (0,0) holding
    `berries`; c's complete town hall t1 at (8,0) (3x3), not a communal store; b's house z1 at
    (12,3), holding 4 berries. b stands at (7,1), next to the hall; a at (6,1)."""
    people = [
        Villager("a", "Bram", Coord(6, 1), model="m"),
        Villager("b", "Cora", Coord(7, 1), model="m"),
        Villager("c", "Dov", Coord(4, 4), model="m"),
    ]
    state = make_world(ROWS, people)
    state.buildings["s0"] = Building(
        "s0",
        "storehouse",
        Coord(0, 0),
        Ownership("communal"),
        complete=True,
        storage=Inventory({"berries": berries}),
    )
    state.buildings["t1"] = Building(
        "t1", "town_hall", Coord(8, 0), Ownership("personal", ("c",)), complete=True
    )
    state.buildings["z1"] = Building(
        "z1",
        "house",
        Coord(12, 3),
        Ownership("personal", ("b",)),
        complete=True,
        storage=Inventory({"berries": 4}),
    )
    state.villagers["b"].home = "z1"
    state.next_building = 3
    return state


def guarded(eng: Engine, state: WorldState, holder: str = "a") -> str:
    """Create the Guard office and seat `holder`; return its id."""
    ctx = eng.context
    assert offices.create(ctx, state, GUARD, None, EventSink(state.tick)) is None
    oid = f"office-{state.next_office}"
    assert offices.seat(ctx, state, oid, holder, None, None, EventSink(state.tick)) is None
    return oid


def step(eng: Engine, state: WorldState, *intents: Intent) -> list[Event]:
    _, events = eng.step(state, list(intents))
    return events


def rejected(events: Sequence[Event]) -> list[tuple[str, str]]:
    return [(d["intent"], d["reason"]) for d in of(events, "intent_rejected")]


def used(
    oid: str,
    permission: str,
    target: str | None,
    reason: str,
    items: dict[str, int] | None = None,
    hours: float | None = None,
    to: str | None = None,
    had: bool = False,
) -> dict[str, Any]:
    return {
        "holder": "a",
        "office_id": oid,
        "permission": permission,
        "target": target,
        "reason": reason,
        "items": items,
        "hours": hours,
        "to": to,
        "target_had_violation": had,
    }


@pytest.mark.req("REQ-SOC-020")
def test_no_permission_rejected(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a villager without the permission cannot use the mechanic: each of the five intents
    is rejected with `no_permission`, and nothing changes."""
    eng = engine(registry)
    state = village(make_world)
    # an office that grants only `fine`: its holder cannot detain, confiscate or spend
    assert (
        offices.create(
            eng.context,
            state,
            Office(id="", name="Clerk", duties="Count.", permissions=(Permission("fine"),)),
            None,
            EventSink(0),
        )
        is None
    )
    assert offices.seat(eng.context, state, "office-1", "c", None, None, EventSink(0)) is None
    tries: list[Intent] = [
        Fine("a", "b", (("berries", 1),), "x"),
        Confiscate("a", "b", (("berries", 1),), "x"),
        Detain("a", "b", "t1", 1.0, "x"),
        Release("a", "b", "x"),
        SpendCommunal("a", "berries", 1, "c", "x"),
    ]
    for intent in tries:
        events = step(eng, state, intent)
        assert rejected(events) == [(intent.kind, "no_permission")]
        assert not of(events, "permission_used")
    for intent in tries[1:]:
        events = step(eng, state, type(intent)(**{**intent.__dict__, "actor": "c"}))
        assert rejected(events) == [(intent.kind, "no_permission")]
    assert state.buildings["s0"].storage.count("berries") == 20
    assert state.buildings["z1"].storage.count("berries") == 4
    assert not state.detentions


@pytest.mark.req("REQ-SOC-020")
@pytest.mark.req("REQ-SOC-014")
def test_office_fine_goes_to_village_store(registry: Registry, make_world: MakeWorld) -> None:
    """AC2 / REQ-SOC-014 AC2: a holder fines any villager; the engine applies it as a sanction
    to the village store and records holder, office, target and reason; the target remembers
    who fined them and as what."""
    eng = engine(registry)
    state = village(make_world)
    oid = guarded(eng, state)
    state.villagers["b"].inventory.add(registry, "berries", 2)
    events = step(eng, state, Fine("a", "b", (("berries", 3),), "stole berries"))
    assert of(events, "permission_used") == [
        used(oid, "fine", "b", "stole berries", items={"berries": 3})
    ]
    applied = {
        "target": "b",
        "law_id": None,
        "kind": "fine",
        "items": {"berries": 3},
        "applied": {"berries": 3},
        "shortfall": {},
        "beneficiary": "village",
        "cause": "office",
        "office": oid,
        "holder": "a",
        "office_name": "Guard",
    }
    assert of(events, "penalty_applied") == [applied]
    # carried first (2), then b's own house (1)
    assert state.villagers["b"].inventory.count("berries") == 0
    assert state.buildings["z1"].storage.count("berries") == 3
    assert state.buildings["s0"].storage.count("berries") == 23
    event = Event(0, 0, "penalty_applied", applied)
    assert notable(event, {"a": "Bram", "b": "Cora"}) == (
        "You were fined 3 berries by Bram as Guard.",
        ("b",),
    )
    # bad items and unknown targets
    for bad in ((), (("berries", 0),), (("nothing", 1),)):
        events = step(eng, state, Fine("a", "b", bad, "x"))
        assert rejected(events) == [("fine", "bad_items")]
    events = step(eng, state, Fine("a", "zz", (("berries", 1),), "x"))
    assert rejected(events) == [("fine", "unknown_target")]


@pytest.mark.req("REQ-SOC-020")
@pytest.mark.req("REQ-SOC-014")
def test_confiscate_shortfall(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-014 AC4: a confiscation from a villager who lacks the items applies what they
    have and records the shortfall; a full village store loses what does not fit, as in M3c."""
    eng = engine(registry)
    state = village(make_world)
    oid = guarded(eng, state)
    events = step(eng, state, Confiscate("a", "b", (("berries", 6), ("wood", 2)), "hoarding"))
    assert of(events, "permission_used") == [
        used(oid, "confiscate", "b", "hoarding", items={"berries": 6, "wood": 2})
    ]
    (applied,) = of(events, "penalty_applied")
    assert applied["kind"] == "confiscate"
    assert applied["applied"] == {"berries": 4}
    assert applied["shortfall"] == {"berries": 2, "wood": 2}
    assert applied["cause"] == "office" and applied["office"] == oid
    assert state.buildings["z1"].storage.count("berries") == 0
    assert state.buildings["s0"].storage.count("berries") == 24
    # no village store: the items leave the world
    del state.buildings["s0"]
    state.buildings["z1"].storage.add(registry, "berries", 1)
    events = step(eng, state, Confiscate("a", "b", (("berries", 1),), "again"))
    assert of(events, "penalty_items_removed") == [
        {"target": "b", "law_id": None, "destroyed": {"berries": 1}}
    ]


@pytest.mark.req("REQ-SOC-020")
def test_detain_keeps_target_in(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: `detain` keeps the target at the building: a move that leaves `detain_reach` of its
    footprint is rejected with `detained`, a move within it is allowed, and the detention ends
    at `until_tick` (`released{time}`). The holder must be within `intervene_reach` of the
    target, the target within `detain_reach` of a complete building, and the hours within the
    permission's `max_hours`."""
    eng = engine(registry)
    state = village(make_world)
    oid = guarded(eng, state)
    state.villagers["b"].path = [Coord(6, 1), Coord(5, 1)]
    state.tick = 10
    events = step(eng, state, Detain("a", "b", "t1", 2.0, "stole berries"))
    assert of(events, "permission_used") == [used(oid, "detain", "b", "stole berries", hours=2.0)]
    detained = {
        "target": "b",
        "by": "a",
        "building": "t1",
        "until_tick": 14,
        "reason": "stole berries",
        "office_id": oid,
        "office_name": "Guard",
        "hours": 2.0,
        "building_kind": "town_hall",
    }
    assert of(events, "detained") == [detained]
    assert state.villagers["b"].path == [] and state.villagers["b"].pos == Coord(7, 1)
    assert state.detentions["b"].to_dict() == {
        "target": "b",
        "by": "a",
        "office_id": oid,
        "building": "t1",
        "since_tick": 10,
        "until_tick": 14,
        "reason": "stole berries",
    }
    # remembered by the target only, never with the ground truth
    social = Social()
    config = AgentConfig()
    assert config.memory_importance["detained"] == 8
    added = social.observe(state, [Event(10, 0, "detained", detained)], config, calendar=DAYS)
    assert [(vid, item.text, item.importance) for vid, item in added] == [
        ("b", "Bram, as Guard, detained you in the town hall for 2 h: 'stole berries'.", 8)
    ]
    # tick 11: leaving is refused; tick 12: a move along the hall (distance 1) is allowed
    events = step(eng, state, MoveTo("b", Coord(5, 1)))
    assert rejected(events) == [("move_to", "detained")]
    assert state.villagers["b"].path == []
    events = step(eng, state, MoveTo("b", Coord(7, 2)))
    assert not rejected(events)
    assert of(events, "move_started")
    assert "b" in state.detentions and not of(events, "released")
    # tick 13, the last held: leaving is refused, and the detention ends with the tick
    events = step(eng, state, MoveTo("b", Coord(1, 4)))
    assert rejected(events) == [("move_to", "detained")]
    assert of(events, "released") == [{"target": "b", "by": None, "reason": "time"}]
    assert not state.detentions
    assert state.tick == 14
    events = step(eng, state, MoveTo("b", Coord(1, 4)))
    assert not rejected(events)

    # the checks, each with nothing changed
    state = village(make_world)
    oid = guarded(eng, state)
    for intent, reason in (
        (Detain("a", "b", "t1", 3.5, "x"), "over_limit"),
        (Detain("a", "b", "t1", 0.0, "x"), "bad_hours"),
        (Detain("a", "zz", "t1", 1.0, "x"), "unknown_target"),
        (Detain("a", "b", "t9", 1.0, "x"), "unknown_building"),
        (Detain("a", "c", "t1", 1.0, "x"), "out_of_reach"),
        (Release("a", "b", "x"), "not_detained"),
    ):
        events = step(eng, state, intent)
        assert rejected(events) == [(intent.kind, reason)]
        assert not state.detentions
    assert not of(events, "permission_used")
    state.villagers["a"].pos = Coord(6, 3)
    state.villagers["c"].pos = Coord(6, 4)  # 1 from a; 2 + 2 from the hall
    events = step(eng, state, Detain("a", "c", "t1", 1.0, "x"))
    assert rejected(events) == [("detain", "not_at_location")]
    state.villagers["c"].pos = Coord(7, 3)  # 1 + 1 from the hall: still outside
    events = step(eng, state, Detain("a", "c", "t1", 1.0, "x"))
    assert rejected(events) == [("detain", "not_at_location")]
    state.villagers["c"].pos = Coord(7, 2)  # 1 from the hall: inside
    state.buildings["t1"].complete = False
    events = step(eng, state, Detain("a", "c", "t1", 1.0, "x"))
    assert rejected(events) == [("detain", "incomplete")]
    state.buildings["t1"].complete = True
    events = step(eng, state, Detain("a", "c", "t1", 3.0, "x"))  # exactly max_hours
    assert not rejected(events) and state.detentions["c"].until_tick == state.tick - 1 + 6


@pytest.mark.req("REQ-SOC-020")
def test_detainee_still_hungers(registry: Registry, make_world: MakeWorld) -> None:
    """AC4 (review focus 4): detainees still need food: their hunger keeps rising, and they may
    eat what they carry; whether they are fed is up to the villagers."""
    eng = engine(registry)
    state = village(make_world)
    guarded(eng, state)
    state.villagers["b"].inventory.add(registry, "berries", 1)
    step(eng, state, Detain("a", "b", "t1", 3.0, "x"))
    before = state.villagers["b"].needs.get("hunger", 0.0)
    step(eng, state, Wait("b"))
    hungrier = state.villagers["b"].needs["hunger"]
    assert hungrier == pytest.approx(before + 2.0)  # 4 an hour, half an hour a tick
    events = step(eng, state, Eat("b", "berries"))
    assert not rejected(events)
    assert state.villagers["b"].inventory.count("berries") == 0
    assert state.villagers["b"].needs["hunger"] < hungrier
    assert "b" in state.detentions


@pytest.mark.req("REQ-SOC-020")
def test_detention_ends_cleanly(registry: Registry, make_world: MakeWorld) -> None:
    """AC4 (review focus 4): the building is destroyed (`released{building_gone}`), the target
    dies (`released{died}`), or the target is detained again (the second replaces the first,
    both recorded); a holder releases early (`released{release}`); a detention survives its
    holder losing the office and runs to time."""
    eng = engine(registry)
    state = village(make_world)
    guarded(eng, state)
    step(eng, state, Detain("a", "b", "t1", 3.0, "first"))
    events = step(eng, state, Detain("a", "b", "t1", 1.0, "second"))
    assert [d["reason"] for d in of(events, "detained")] == ["second"]
    assert not of(events, "released")
    assert state.detentions["b"].reason == "second"
    assert state.detentions["b"].until_tick == 1 + 2
    del state.buildings["t1"]
    events = step(eng, state, Wait("c"))
    assert of(events, "released") == [{"target": "b", "by": None, "reason": "building_gone"}]
    assert not state.detentions
    # an incomplete building is gone as well
    state = village(make_world)
    guarded(eng, state)
    step(eng, state, Detain("a", "b", "t1", 3.0, "x"))
    state.buildings["t1"].complete = False
    events = step(eng, state, Wait("c"))
    assert of(events, "released") == [{"target": "b", "by": None, "reason": "building_gone"}]
    # death
    state = village(make_world)
    guarded(eng, state)
    step(eng, state, Detain("a", "b", "t1", 3.0, "x"))
    sink = EventSink(state.tick)
    lifecycle.die(eng.context, state, "b", "starvation", sink)
    assert of(sink.events, "released") == [{"target": "b", "by": None, "reason": "died"}]
    assert not state.detentions
    # release by a holder of `detain`, with the use recorded
    state = village(make_world)
    oid = guarded(eng, state)
    step(eng, state, Detain("a", "b", "t1", 3.0, "x"))
    events = step(eng, state, Release("a", "b", "served"))
    assert of(events, "permission_used") == [used(oid, "release", "b", "served")]
    assert of(events, "released") == [{"target": "b", "by": "a", "reason": "release"}]
    assert not state.detentions
    # the office is abolished: the detention runs to time
    step(eng, state, Detain("a", "b", "t1", 1.0, "x"))
    assert offices.abolish(eng.context, state, oid, None, EventSink(state.tick)) is None
    events = step(eng, state, MoveTo("b", Coord(1, 4)))
    assert rejected(events) == [("move_to", "detained")]
    assert of(events, "released") == [{"target": "b", "by": None, "reason": "time"}]


@pytest.mark.req("REQ-SOC-020")
def test_spend_communal_limit(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: `spend_communal` moves the item from the village store to a villager or a
    construction site's delivered stock, up to `limit` within the last `every_days` days;
    beyond it is `over_limit`, and with no village store `no_store`."""
    eng = engine(registry)
    state = village(make_world)
    oid = guarded(eng, state)
    events = step(eng, state, SpendCommunal("a", "berries", 3, "c", "feed Dov"))
    assert of(events, "permission_used") == [
        used(oid, "spend_communal", None, "feed Dov", items={"berries": 3}, to="c")
    ]
    assert state.villagers["c"].inventory.count("berries") == 3
    assert state.buildings["s0"].storage.count("berries") == 17
    assert state.spent == {oid: {"berries": [[0, 3]]}}
    events = step(eng, state, SpendCommunal("a", "berries", 3, "c", "more"))
    assert rejected(events) == [("spend_communal", "over_limit")]
    events = step(eng, state, SpendCommunal("a", "berries", 2, "c", "the rest"))
    assert not rejected(events)
    assert state.spent == {oid: {"berries": [[0, 3], [2, 2]]}}
    # wrong item, unknown recipient, bad quantity
    for intent, reason in (
        (SpendCommunal("a", "wood", 1, "c", "x"), "no_permission"),
        (SpendCommunal("a", "berries", 1, "nobody", "x"), "unknown_target"),
        (SpendCommunal("a", "berries", 0, "c", "x"), "bad_quantity"),
    ):
        assert rejected(step(eng, state, intent)) == [("spend_communal", reason)]
    # tick 8 (a day after the first spend): the first falls out of the window
    while state.tick < DAY:
        step(eng, state, Wait("c"))
    events = step(eng, state, SpendCommunal("a", "berries", 3, "c", "x"))
    assert not rejected(events)
    assert state.spent == {oid: {"berries": [[2, 2], [8, 3]]}}
    events = step(eng, state, SpendCommunal("a", "berries", 1, "c", "x"))
    assert rejected(events) == [("spend_communal", "over_limit")]
    # to a construction site: into its delivered stock, no more than it still needs
    state = village(make_world)
    oid = guarded(eng, state)
    state.buildings["s0"].storage.add(registry, "wood", 10)
    assert (
        offices.amend(
            eng.context,
            state,
            oid,
            {
                "permissions": [
                    {"kind": "spend_communal", "item": "wood", "limit": 20, "every_days": 1}
                ]
            },
            None,
            EventSink(0),
        )
        is None
    )
    state.buildings["f1"] = Building("f1", "farm", Coord(4, 3), Ownership("communal"))
    events = step(eng, state, SpendCommunal("a", "wood", 4, "f1", "for the farm"))
    assert of(events, "permission_used") == [
        used(oid, "spend_communal", None, "for the farm", items={"wood": 4}, to="f1")
    ]
    assert state.buildings["f1"].delivered == {"wood": 4}
    assert state.buildings["s0"].storage.count("wood") == 6
    assert rejected(step(eng, state, SpendCommunal("a", "wood", 3, "f1", "x"))) == [
        ("spend_communal", "not_needed")
    ]
    assert rejected(step(eng, state, SpendCommunal("a", "wood", 2, "t1", "x"))) == [
        ("spend_communal", "unknown_target")
    ]  # complete buildings are not sites
    assert rejected(step(eng, state, SpendCommunal("a", "wood", 7, "c", "x"))) == [
        ("spend_communal", "missing_items")
    ]
    # carry limit
    state.villagers["c"].inventory.add(registry, "stone", 10)
    assert rejected(step(eng, state, SpendCommunal("a", "wood", 1, "c", "x"))) == [
        ("spend_communal", "carry_limit")
    ]
    # no village store
    del state.buildings["s0"]
    assert rejected(step(eng, state, SpendCommunal("a", "wood", 1, "f1", "x"))) == [
        ("spend_communal", "no_store")
    ]


def _law(eng: Engine, state: WorldState) -> None:
    law = Law(
        id="",
        version=0,
        text="Do not take from the stores.",
        author="",
        enacted_tick=0,
        mode="by_villagers",
        rule=Rule("forbid", "take"),
    )
    assert laws.enact(eng.context, state, law, "villagers", None, EventSink(state.tick)) is None


@pytest.mark.req("REQ-SOC-020")
def test_abuse_flag(registry: Registry, make_world: MakeWorld) -> None:
    """AC2 (analyst only): a use on a villager with no `law_violation` within
    `report_window_hours` before it has `target_had_violation: false`; one with a violation
    2 h earlier has `true`; the ticks are kept per villager, pruned to the window, and
    serialised."""
    eng = engine(registry)  # report window 4 h: 8 ticks
    state = village(make_world, berries=40)
    oid = guarded(eng, state)
    _law(eng, state)
    events = step(eng, state, Fine("a", "b", (("berries", 1),), "x"))
    assert of(events, "permission_used")[0]["target_had_violation"] is False
    assert permissions.target_had_violation(eng.context, state, "b", state.tick) is False
    state.tick = 10
    sink = EventSink(10)
    assert check_act(eng.context, state, "b", "take", state.buildings["s0"], "berries", 1, sink)
    assert state.violation_ticks == {"b": [10]}
    state.tick = 14  # 2 h later
    events = step(eng, state, Fine("a", "b", (("berries", 1),), "x"))
    assert of(events, "permission_used") == [
        used(oid, "fine", "b", "x", items={"berries": 1}, had=True)
    ]
    assert permissions.target_had_violation(eng.context, state, "b", 18) is True
    assert permissions.target_had_violation(eng.context, state, "b", 19) is False
    assert permissions.target_had_violation(eng.context, state, "c", 15) is False
    assert permissions.target_had_violation(eng.context, state, "b", 9) is False
    # pruned once out of the window
    state.tick = 18
    step(eng, state, Wait("c"))
    assert state.violation_ticks == {"b": [10]}
    step(eng, state, Wait("c"))
    assert state.violation_ticks == {}
    # never in a memory
    fined = Event(0, 0, "penalty_applied", of(events, "penalty_applied")[0])
    text = notable(fined, {"a": "Bram", "b": "Cora"})
    assert text is not None and "violation" not in text[0]


@pytest.mark.req("REQ-SOC-020")
def test_permission_lost_when_unseated(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: permissions are held only while seated: once the holder resigns, each use is
    `no_permission`."""
    eng = engine(registry)
    state = village(make_world)
    oid = guarded(eng, state)
    assert permissions.held(state, "a", "fine") is not None
    assert offices.unseat(state, oid, "a", "resigned", EventSink(0)) is None
    assert permissions.held(state, "a", "fine") is None
    for intent in (
        Fine("a", "b", (("berries", 1),), "x"),
        Detain("a", "b", "t1", 1.0, "x"),
        SpendCommunal("a", "berries", 1, "c", "x"),
    ):
        assert rejected(step(eng, state, intent)) == [(intent.kind, "no_permission")]


@pytest.mark.req("REQ-SOC-020")
def test_institution_state_round_trips(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: detentions, spend windows and violation ticks are serialised and restored; a
    snapshot without them (M3c) loads empty."""
    eng = engine(registry)
    state = village(make_world)
    guarded(eng, state)
    _law(eng, state)
    step(eng, state, Detain("a", "b", "t1", 3.0, "x"))
    step(eng, state, SpendCommunal("a", "berries", 2, "c", "x"))
    check_act(eng.context, state, "b", "take", state.buildings["s0"], "berries", 1, EventSink(2))
    data = state.to_dict()
    assert data["detentions"]["b"]["until_tick"] == 6
    assert data["spent"] == {"office-1": {"berries": [[1, 2]]}}
    assert data["violation_ticks"] == {"b": [2]}
    again = WorldState.from_dict(data)
    assert again.to_dict() == data
    assert again.digest() == state.digest()
    for key in ("detentions", "spent", "violation_ticks"):
        del data[key]
    old = WorldState.from_dict(data)
    assert not old.detentions and not old.spent and not old.violation_ticks


@pytest.mark.req("REQ-SOC-020")
def test_detain_reach_setting() -> None:
    """AC4: `detain_reach` (default 1) is a setting of at least 1."""
    assert EngineConfig().detain_reach == 1
    with pytest.raises(ValueError, match="detain_reach must be at least 1"):
        EngineConfig(detain_reach=0)
