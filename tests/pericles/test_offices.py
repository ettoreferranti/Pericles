"""Offices in core: records, changes, seats, terms, pay, the village store and what holders know
and inspect (REQ-SOC-018, REQ-SOC-023)."""

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.memories import notable
from pericles.agents.social import Social
from pericles.core import inspection, laws, lifecycle, offices
from pericles.core.buildings import Building, Ownership, village_store
from pericles.core.calendar import Calendar, Season
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import Inspect, Resign, Take
from pericles.core.inventory import Inventory
from pericles.core.offices import Office, Pay, Permission, Seat
from pericles.core.state import Villager, WorldState

MakeWorld = Callable[..., WorldState]
DAYS = Calendar(seasons=(Season("year", 100),), day_minutes=4, sunrise_minute=0, sunset_minute=2)
DAY = DAYS.ticks_per_day  # 4
ROWS = ("............", "............", "............", "............")
GUARD = Office(
    id="",
    name="Guard",
    duties="Watch the storehouse.",
    pay=Pay("berries", 3, 1, "village"),
    term_days=2,
    permissions=(Permission("fine"),),
)


def of(events: list[Event], kind: str) -> list[dict[str, Any]]:
    return [dict(e.data) for e in events if e.kind == kind]


def engine(registry: Registry, **cfg: Any) -> Engine:
    return Engine(registry, EngineConfig(calendar=DAYS, **cfg))


def village(make_world: MakeWorld, berries: int = 20) -> WorldState:
    """Adults a, b, c (with models) and child k; a complete communal storehouse s0 at (0,0)
    holding `berries`; a's house z1 at (8,0)."""
    people = [Villager(v, v.upper(), Coord(4, 0), model="m") for v in "abc"]
    people.append(Villager("k", "K", Coord(4, 1), adult=False))
    state = make_world(ROWS, people)
    state.buildings["s0"] = Building(
        "s0",
        "storehouse",
        Coord(0, 0),
        Ownership("communal"),
        complete=True,
        storage=Inventory({"berries": berries}),
    )
    state.buildings["z1"] = Building(
        "z1", "house", Coord(8, 0), Ownership("personal", ("a",)), complete=True
    )
    state.villagers["a"].home = "z1"
    state.next_building = 2
    return state


def created(ctx: Context, state: WorldState, draft: Office = GUARD) -> str:
    assert offices.create(ctx, state, draft, None, EventSink(state.tick)) is None
    return f"office-{state.next_office}"


@pytest.mark.req("REQ-SOC-018")
def test_office_create_amend_abolish_events(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: an office is created (id `office-<n>`, full record in `office_created`), amended
    (`office_amended` with the change; refused `seats_below_holders` below its holders) and
    abolished (`office_abolished`, each seat vacated with `abolished`)."""
    ctx = engine(registry).context
    state = village(make_world)
    state.tick = 7
    sink = EventSink(7)
    draft = replace(GUARD, id="ignored", name="  Guard ", holders=(Seat("x", 0, None),))
    assert offices.create(ctx, state, draft, "meeting-1", sink) is None
    record = {
        "id": "office-1",
        "name": "Guard",
        "duties": "Watch the storehouse.",
        "seats": 1,
        "holders": [],
        "pay": {"item": "berries", "qty": 3, "every_days": 1, "source": "village"},
        "term_days": 2,
        "permissions": [{"kind": "fine"}],
        "removal": "vote",
        "stores": [],
        "created_tick": 7,
    }
    assert of(sink.events, "office_created") == [{"office": record, "meeting": "meeting-1"}]
    assert state.offices["office-1"].to_dict() == record
    assert Office.from_dict(record) == state.offices["office-1"]
    assert state.next_office == 1
    assert offices.create(ctx, state, GUARD, None, sink) is None
    assert sorted(state.offices) == ["office-1", "office-2"]

    sink = EventSink(8)
    change = {"name": "Watch", "seats": 2}
    assert offices.amend(ctx, state, "office-1", change, "meeting-2", sink) is None
    (amended,) = of(sink.events, "office_amended")
    assert amended == {
        "office": {**record, "name": "Watch", "seats": 2},
        "change": change,
        "meeting": "meeting-2",
    }
    assert state.offices["office-1"].seats == 2
    assert offices.amend(ctx, state, "office-9", change, None, sink) == "unknown_office"
    assert offices.amend(ctx, state, "office-1", {}, None, sink) == "empty change"
    assert offices.amend(ctx, state, "office-1", {"id": "x"}, None, sink) == "unknown change 'id'"
    assert offices.amend(ctx, state, "office-1", {"seats": 0}, None, sink) == (
        "seats must be at least 1"
    )
    for vid in "ab":
        assert offices.seat(ctx, state, "office-1", vid, None, None, sink) is None
    assert offices.amend(ctx, state, "office-1", {"seats": 1}, None, sink) == (
        "seats_below_holders"
    )
    assert offices.amend(ctx, state, "office-1", {"seats": 2}, None, sink) is None
    assert len(of(sink.events, "office_amended")) == 2

    sink = EventSink(9)
    assert offices.abolish(ctx, state, "office-1", "meeting-3", sink) is None
    assert of(sink.events, "office_abolished") == [
        {"office_id": "office-1", "holders": ["a", "b"], "meeting": "meeting-3"}
    ]
    assert of(sink.events, "office_vacated") == [
        {"office_id": "office-1", "villager": v, "reason": "abolished", "office_name": "Watch"}
        for v in "ab"
    ]
    assert "office-1" not in state.offices
    assert offices.abolish(ctx, state, "office-1", None, sink) == "unknown_office"


BAD: list[tuple[dict[str, Any], str]] = [
    ({"name": "  "}, "empty name"),
    ({"name": "x" * 41}, "name too long"),
    ({"duties": ""}, "empty duties"),
    ({"duties": "x" * 201}, "duties too long"),
    ({"seats": 0}, "seats must be at least 1"),
    ({"pay": Pay("gems", 1, 1)}, "unknown pay item 'gems'"),
    ({"pay": Pay("berries", 0, 1)}, "pay qty must be at least 1"),
    ({"pay": Pay("berries", 1, 0)}, "pay every_days must be at least 1"),
    ({"pay": Pay("berries", 1, 1, "h9")}, "pay source 'h9' is not a store"),
    ({"pay": Pay("berries", 1, 1, "c0")}, "pay source 'c0' is not a store"),
    ({"term_days": 0}, "term_days must be in 1..60"),
    ({"term_days": 61}, "term_days must be in 1..60"),
    ({"removal": "duel"}, "unknown removal rule 'duel'"),
    ({"permissions": (Permission("banish"),)}, "unknown permission 'banish'"),
    ({"permissions": (Permission("detain"),)}, "detain needs max_hours above 0"),
    ({"permissions": (Permission("detain", max_hours=0),)}, "detain needs max_hours above 0"),
    (
        {"permissions": (Permission("spend_communal", item="gems", limit=1, every_days=1),)},
        "unknown spend_communal item 'gems'",
    ),
    (
        {"permissions": (Permission("spend_communal", item="berries", limit=0, every_days=1),)},
        "spend_communal limit must be at least 1",
    ),
    (
        {"permissions": (Permission("spend_communal", item="berries", limit=1, every_days=0),)},
        "spend_communal every_days must be at least 1",
    ),
    ({"stores": ("s0", "c0")}, "store 'c0' is not a store"),
    ({"stores": ("nowhere",)}, "store 'nowhere' is not a store"),
    ({"stores": ("s0", "z1")}, "store 'z1' is not a communal store"),
    ({"pay": Pay("berries", 1, 1, "z1")}, "pay source 'z1' is not a communal store"),
]


@pytest.mark.req("REQ-SOC-018")
@pytest.mark.parametrize(("change", "reason"), BAD)
def test_office_problems(
    registry: Registry, make_world: MakeWorld, change: dict[str, Any], reason: str
) -> None:
    """AC1: an invalid office is refused with its reason and creates nothing; the boundary
    values (name of 40, duties of 200, term of 1 and 60, detain of a fraction of an hour, the
    village or a complete communal store as source) are accepted. A villager's own store (z1,
    a's house) may be neither the pay source nor a watched store (R25)."""
    ctx = engine(registry).context
    state = village(make_world)
    state.buildings["c0"] = Building(
        "c0", "farm", Coord(0, 3), Ownership("communal"), complete=True
    )
    sink = EventSink(0)
    assert offices.create(ctx, state, replace(GUARD, **change), None, sink) == reason
    assert not sink.events and not state.offices and state.next_office == 0
    for fine in (
        {"name": "x" * 40, "duties": "x" * 200, "term_days": 1},
        {"term_days": 60, "pay": Pay("berries", 1, 1, "s0"), "stores": ("s0",)},
        {"term_days": None, "pay": None, "seats": 3},
        {
            "permissions": (
                Permission("confiscate"),
                Permission("detain", max_hours=0.5),
                Permission("spend_communal", item="berries", limit=1, every_days=1),
            )
        },
    ):
        assert offices.office_problem(ctx, state, replace(GUARD, **fine)) is None


@pytest.mark.req("REQ-SOC-018")
def test_seat_term_and_reelection(registry: Registry, make_world: MakeWorld) -> None:
    """AC1/AC5: a seat's term ends `term_days` after it starts (`office_vacated{term_end}` at
    that tick, not before); a full office needs the holder it replaces (who is `removed`);
    re-seating a holder restarts their term; an office without a term never ends it."""
    ctx = engine(registry).context
    state = village(make_world)
    oid = created(ctx, state)
    state.tick = 5
    sink = EventSink(5)
    assert offices.seat(ctx, state, oid, "a", None, "meeting-1", sink) is None
    assert of(sink.events, "office_seated") == [
        {
            "office_id": oid,
            "villager": "a",
            "term_end_tick": 5 + 2 * DAY,
            "replaces": None,
            "meeting": "meeting-1",
            "office_name": "Guard",
        }
    ]
    assert state.offices[oid].holders == (Seat("a", 5, 13),)
    assert offices.seat(ctx, state, oid, "b", None, None, sink) == "office_full"
    assert offices.seat(ctx, state, oid, "b", "c", None, sink) == "not_holder"
    assert offices.seat(ctx, state, "office-9", "b", None, None, sink) == "unknown_office"
    assert offices.seat(ctx, state, oid, "zed", None, None, sink) == "unknown_villager"
    # re-election restarts the term, in the same seat
    state.tick = 9
    assert offices.seat(ctx, state, oid, "a", None, None, sink) is None
    assert state.offices[oid].holders == (Seat("a", 9, 17),)
    for tick in range(10, 17):
        state.tick = tick
        sink = EventSink(tick)
        offices.settle(ctx, state, sink)
        assert not of(sink.events, "office_vacated")
    state.tick = 17
    sink = EventSink(17)
    offices.settle(ctx, state, sink)
    assert of(sink.events, "office_vacated") == [
        {"office_id": oid, "villager": "a", "reason": "term_end", "office_name": "Guard"}
    ]
    assert state.offices[oid].holders == ()
    # a replacement
    assert offices.seat(ctx, state, oid, "b", None, None, sink) is None
    sink = EventSink(17)
    assert offices.seat(ctx, state, oid, "c", "b", "meeting-2", sink) is None
    assert of(sink.events, "office_vacated") == [
        {"office_id": oid, "villager": "b", "reason": "removed", "office_name": "Guard"}
    ]
    assert of(sink.events, "office_seated")[0]["replaces"] == "b"
    assert state.offices[oid].holders == (Seat("c", 17, 25),)
    # no term: never ends
    forever = created(ctx, state, replace(GUARD, term_days=None, pay=None))
    assert offices.seat(ctx, state, forever, "a", None, None, sink) is None
    assert state.offices[forever].holders == (Seat("a", 17, None),)
    state.tick = 17 + 1000
    offices.settle(ctx, state, EventSink(state.tick))
    assert state.offices[forever].holders == (Seat("a", 17, None),)
    # unseat
    sink = EventSink(state.tick)
    assert offices.unseat(state, forever, "b", "removed", sink) == "not_holder"
    assert offices.unseat(state, forever, "a", "removed", sink) is None
    assert state.offices[forever].holders == ()


def pay_ticks(
    ctx: Context, state: WorldState, ticks: range
) -> list[tuple[int, str, dict[str, Any]]]:
    found = []
    for tick in ticks:
        state.tick = tick
        sink = EventSink(tick)
        offices.settle(ctx, state, sink)
        found += [(tick, e.kind, dict(e.data)) for e in sink.events if e.kind.startswith("office")]
    return found


@pytest.mark.req("REQ-SOC-018")
def test_pay_each_period(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a holder is paid at each positive multiple of `every_days` days since their seat,
    from the source store into what they carry (`office_pay`); what they cannot carry goes to
    their home store."""
    ctx = engine(registry).context
    state = village(make_world)
    oid = created(ctx, state, replace(GUARD, term_days=None, pay=Pay("berries", 3, 2, "s0")))
    state.tick = 2
    assert offices.seat(ctx, state, oid, "a", None, None, EventSink(2)) is None
    found = pay_ticks(ctx, state, range(2, 19))
    pay = {"office_id": oid, "holder": "a", "items": {"berries": 3}, "source": "s0"}
    assert found == [(10, "office_pay", pay), (18, "office_pay", pay)]
    assert state.villagers["a"].inventory.count("berries") == 6
    assert state.buildings["s0"].storage.count("berries") == 14
    # a holder with room for 2 (0.2 each): 1 goes to their home store
    ctx = engine(registry, carry_limit=0.5).context
    state = village(make_world)
    oid = created(ctx, state, replace(GUARD, term_days=None, pay=Pay("berries", 3, 1, "s0")))
    assert offices.seat(ctx, state, oid, "a", None, None, EventSink(0)) is None
    found = pay_ticks(ctx, state, range(1, DAY + 1))
    assert found == [(DAY, "office_pay", pay)]
    assert state.villagers["a"].inventory.count("berries") == 2
    assert state.buildings["z1"].storage.count("berries") == 1
    assert state.buildings["s0"].storage.count("berries") == 17


@pytest.mark.req("REQ-SOC-018")
def test_pay_shortfall_recorded(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: the source holds 1 of the 3 owed: 1 is paid and 2 are short (`office_pay_short`),
    and the holder remembers it. What has no room on the holder or at home stays in the
    source and is short too."""
    ctx = engine(registry).context
    state = village(make_world, berries=1)
    oid = created(ctx, state)
    assert offices.seat(ctx, state, oid, "a", None, None, EventSink(0)) is None
    found = pay_ticks(ctx, state, range(1, DAY + 1))
    short = {
        "office_id": oid,
        "holder": "a",
        "owed": {"berries": 3},
        "paid": {"berries": 1},
        "shortfall": {"berries": 2},
        "source": "s0",
        "office_name": "Guard",
    }
    assert found == [
        (
            DAY,
            "office_pay",
            {"office_id": oid, "holder": "a", "items": {"berries": 1}, "source": "s0"},
        ),
        (DAY, "office_pay_short", short),
    ]
    assert state.villagers["a"].inventory.count("berries") == 1
    assert state.buildings["s0"].storage.count("berries") == 0
    event = Event(DAY, 1, "office_pay_short", short)
    assert notable(event, {"a": "A"}) == (
        "You were paid 1 of 3 berries for office-1 Guard (2 short).",
        ("a",),
    )
    social = Social()
    config = AgentConfig()
    assert config.memory_importance["office_pay_short"] == 7
    added = social.observe(state, [event], config, calendar=DAYS)
    assert [(vid, item.text, item.importance) for vid, item in added] == [
        ("a", "You were paid 1 of 3 berries for office-1 Guard (2 short).", 7)
    ]
    # no room on the holder and no home: everything stays in the source
    state = village(make_world, berries=10)
    ctx = engine(registry, carry_limit=0.1).context
    state.villagers["a"].home = None
    oid = created(ctx, state)
    assert offices.seat(ctx, state, oid, "a", None, None, EventSink(0)) is None
    found = pay_ticks(ctx, state, range(1, DAY + 1))
    assert [kind for _, kind, _ in found] == ["office_pay_short"]
    assert found[0][2]["paid"] == {} and found[0][2]["shortfall"] == {"berries": 3}
    assert state.buildings["s0"].storage.count("berries") == 10


@pytest.mark.req("REQ-SOC-018")
def test_no_village_store_is_shortfall(registry: Registry, make_world: MakeWorld) -> None:
    """AC3 (review focus 2): the village store is the first complete communal store by id, or
    of `village_store_building`'s kind when set; with none (absent, incomplete or destroyed),
    pay from the village is all shortfall, with no source."""
    ctx = engine(registry).context
    state = village(make_world)
    assert village_store(ctx, state) is state.buildings["s0"]
    state.buildings["s9"] = Building(
        "s9", "storehouse", Coord(0, 3), Ownership("communal"), complete=True
    )
    state.buildings["m0"] = Building(
        "m0", "mill", Coord(5, 3), Ownership("communal"), complete=True
    )
    assert village_store(ctx, state) is state.buildings["m0"]  # first by id
    by_kind = engine(registry, village_store_building="storehouse").context
    assert village_store(by_kind, state) is state.buildings["s0"]
    state.buildings["s0"].complete = False
    assert village_store(by_kind, state) is state.buildings["s9"]
    del state.buildings["s9"]
    assert village_store(by_kind, state) is None
    state.buildings["m0"].ownership = Ownership("personal", ("b",))
    assert village_store(ctx, state) is None

    oid = created(ctx, state)
    assert offices.seat(ctx, state, oid, "a", None, None, EventSink(0)) is None
    found = pay_ticks(ctx, state, range(1, DAY + 1))
    assert found == [
        (
            DAY,
            "office_pay_short",
            {
                "office_id": oid,
                "holder": "a",
                "owed": {"berries": 3},
                "paid": {},
                "shortfall": {"berries": 3},
                "source": None,
                "office_name": "Guard",
            },
        )
    ]
    # a named source that is gone is a shortfall too
    state = village(make_world)
    oid = created(ctx, state, replace(GUARD, pay=Pay("berries", 3, 1, "s0")))
    assert offices.seat(ctx, state, oid, "a", None, None, EventSink(0)) is None
    del state.buildings["s0"]
    found = pay_ticks(ctx, state, range(1, DAY + 1))
    assert [(k, d["source"], d["paid"]) for _, k, d in found] == [("office_pay_short", None, {})]


@pytest.mark.req("REQ-SOC-018")
def test_holder_death_vacates_and_stops_pay(registry: Registry, make_world: MakeWorld) -> None:
    """AC5 (review focus 1): a holder's death vacates every seat they hold (`died`), and no pay
    is sent to them afterwards."""
    eng = engine(registry)
    ctx = eng.context
    state = village(make_world)
    first = created(ctx, state)
    second = created(ctx, state, replace(GUARD, name="Judge"))
    third = created(ctx, state, replace(GUARD, name="Clerk"))
    for oid in (first, second):
        assert offices.seat(ctx, state, oid, "a", None, None, EventSink(0)) is None
    assert offices.seat(ctx, state, third, "b", None, None, EventSink(0)) is None
    sink = EventSink(1)
    eng.kill(state, "a", "accident", sink)
    assert of(sink.events, "office_vacated") == [
        {"office_id": first, "villager": "a", "reason": "died", "office_name": "Guard"},
        {"office_id": second, "villager": "a", "reason": "died", "office_name": "Judge"},
    ]
    assert state.offices[first].holders == () == state.offices[second].holders
    found = pay_ticks(ctx, state, range(2, DAY + 1))
    assert [(k, d["holder"]) for _, k, d in found] == [("office_pay", "b")]
    assert state.buildings["s0"].storage.count("berries") == 17


@pytest.mark.req("REQ-SOC-018")
def test_resign(registry: Registry, make_world: MakeWorld) -> None:
    """AC5: a holder may resign anywhere (`office_vacated{resigned}`); a non-holder is rejected
    `not_holder`, an unknown office `unknown_office`."""
    eng = engine(registry)
    state = village(make_world)
    oid = created(eng.context, state)
    assert offices.seat(eng.context, state, oid, "a", None, None, EventSink(0)) is None
    state.villagers["a"].pos = Coord(11, 3)
    events = eng.step(state, [Resign("a", oid), Resign("b", oid), Resign("c", "office-9")])[1]
    assert of(events, "office_vacated") == [
        {"office_id": oid, "villager": "a", "reason": "resigned", "office_name": "Guard"}
    ]
    rejected = sorted((d["actor"], d["intent"], d["reason"]) for d in of(events, "intent_rejected"))
    assert rejected == [("b", "resign", "not_holder"), ("c", "resign", "unknown_office")]
    assert state.offices[oid].holders == ()


@pytest.mark.req("REQ-SOC-018")
def test_universal_awareness_teaches_offices(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: under `law_awareness: universal` creating an office teaches every living adult
    (`office_learned{universal}`), and a villager coming of age learns every office in force;
    under `known` nobody learns it at creation. Learning twice is a no-op."""
    for awareness in ("universal", "known"):
        ctx = engine(registry, law_awareness=awareness, adult_age_days=1).context
        state = village(make_world)
        state.villagers["k"].born_tick = -DAY
        sink = EventSink(0)
        assert offices.create(ctx, state, GUARD, None, sink) is None
        learned = of(sink.events, "office_learned")
        sink = EventSink(0)
        lifecycle.come_of_age(ctx, state, sink)
        assert state.villagers["k"].adult
        if awareness == "known":
            assert not learned and not state.office_knowledge
            assert not of(sink.events, "office_learned")
            continue
        assert learned == [
            {"villager": v, "office_id": "office-1", "how": "universal"} for v in "abc"
        ]
        assert of(sink.events, "office_learned") == [
            {"villager": "k", "office_id": "office-1", "how": "universal"}
        ]
        assert state.office_knowledge == {v: ["office-1"] for v in "abck"}
        sink = EventSink(0)
        offices.learn_office(state, "a", "office-1", "board", sink)
        assert not sink.events


@pytest.mark.req("REQ-SOC-018")
def test_board_teaches_offices(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: an awake adult on the town square learns every office in force (`how: board`),
    in id order; one off the square learns nothing; a new office is learned on the next look.
    An abolished office is forgotten by everyone."""
    ctx = engine(registry, board_building="board").context
    state = village(make_world)
    state.buildings["b0"] = Building(
        "b0", "board", Coord(4, 3), Ownership("communal"), complete=True
    )
    for _ in range(10):
        created(ctx, state)
    state.villagers["a"].pos = Coord(11, 3)  # off the square
    state.villagers["b"].pos = Coord(4, 2)  # on it
    state.villagers["c"].pos = Coord(11, 0)  # off it
    sink = EventSink(0)
    laws.learn_from_board(ctx, state, sink)
    ids = [f"office-{n}" for n in range(1, 11)]
    assert of(sink.events, "office_learned") == [
        {"villager": "b", "office_id": oid, "how": "board"} for oid in ids
    ]
    assert state.office_knowledge == {"b": ids}
    state.tick = 1
    created(ctx, state)
    sink = EventSink(1)
    laws.learn_from_board(ctx, state, sink)
    assert of(sink.events, "office_learned") == [
        {"villager": "b", "office_id": "office-11", "how": "board"}
    ]
    assert offices.abolish(ctx, state, "office-2", None, EventSink(1)) is None
    assert "office-2" not in state.office_knowledge["b"]


@pytest.mark.req("REQ-SOC-023")
def test_holder_discovers_communal_loss(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: the holder of an office whose `stores` lists a communal store inspects it as an
    owner would: a take by someone else is found as a loss on their next inspection; their
    own takes and pay drawn from it are not; a non-holder finds nothing."""
    eng = engine(registry)
    ctx = eng.context
    state = village(make_world)
    for vid in "abc":
        state.villagers[vid].pos = Coord(3, 0)
    oid = created(ctx, state, replace(GUARD, stores=("s0",), term_days=None))
    assert offices.seat(ctx, state, oid, "a", None, None, EventSink(0)) is None
    found = pay_ticks(ctx, state, range(1, DAY + 1))  # pay drawn from s0
    assert [k for _, k, _ in found] == ["office_pay"]
    state.tick = DAY + 1
    events = eng.step(state, [Take("a", "s0", "berries", 2), Inspect("c", "s0")])[1]
    assert not of(events, "loss_discovered")
    events = eng.step(state, [Inspect("a", "s0")])[1]
    assert not of(events, "loss_discovered")
    events = eng.step(state, [Take("b", "s0", "berries", 4)])[1]
    assert of(events, "item_taken")
    events = eng.step(state, [Inspect("a", "s0"), Inspect("c", "s0")])[1]
    (loss,) = of(events, "loss_discovered")
    assert loss["owner"] == "a" and loss["store"] == "s0" and loss["items"] == {"berries": 4}
    # a take by the holder after a theft reveals it too
    events = eng.step(state, [Take("b", "s0", "berries", 1)])[1]
    events = eng.step(state, [Take("a", "s0", "berries", 1)])[1]
    (loss,) = of(events, "loss_discovered")
    assert loss["items"] == {"berries": 1}


@pytest.mark.req("REQ-SOC-023")
def test_store_no_longer_communal_is_neither_kept_nor_paid_from(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1 (R25): once an office's store stops being communal (it became b's), its holder no
    longer keeps it (no keeper, no inspection, no view shifted) and pay named from it is all
    shortfall, with no source, so nothing leaves a villager's store for an office."""
    eng = engine(registry)
    ctx = eng.context
    state = village(make_world)
    for vid in "abc":
        state.villagers[vid].pos = Coord(3, 0)
    office = replace(GUARD, stores=("s0",), term_days=None, pay=Pay("berries", 3, 1, "s0"))
    oid = created(ctx, state, office)
    assert offices.seat(ctx, state, oid, "a", None, None, EventSink(0)) is None
    store = state.buildings["s0"]
    assert inspection.keepers(state, store) == ["a"]
    store.ownership = Ownership("personal", ("b",))
    assert inspection.keepers(state, store) == []
    found = pay_ticks(ctx, state, range(1, DAY + 1))
    assert [(k, d["source"], d["paid"]) for _, k, d in found] == [("office_pay_short", None, {})]
    assert store.storage.count("berries") == 20
    state.tick = DAY + 1
    events = eng.step(state, [Take("b", "s0", "berries", 4)])[1]
    assert of(events, "item_taken")
    events = eng.step(state, [Inspect("a", "s0")])[1]
    assert not of(events, "loss_discovered")


@pytest.mark.req("REQ-SOC-023")
def test_estate_stored_in_a_kept_store_shifts_the_keepers_view(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: an heirless estate stored into a communal store a holder keeps shifts the holder's
    view by what went in, so a later theft of that much is still found."""
    eng = engine(registry)
    ctx = eng.context
    state = village(make_world)
    for vid in "abc":
        state.villagers[vid].pos = Coord(3, 0)
    oid = created(ctx, state, replace(GUARD, stores=("s0",), term_days=None, pay=None))
    assert offices.seat(ctx, state, oid, "a", None, None, EventSink(0)) is None
    assert state.store_seen["a"]["s0"] == {"berries": 20}
    state.villagers["c"].inventory = Inventory({"berries": 3})
    sink = EventSink(0)
    eng.kill(state, "c", "accident", sink)
    assert [(d["building"], d["qty"]) for d in of(sink.events, "estate_stored")] == [("s0", 3)]
    assert state.store_seen["a"]["s0"] == {"berries": 23}
    state.tick = 1
    eng.step(state, [Take("b", "s0", "berries", 3)])
    events = eng.step(state, [Inspect("a", "s0")])[1]
    (loss,) = of(events, "loss_discovered")
    assert loss["items"] == {"berries": 3}


@pytest.mark.req("REQ-SOC-018")
def test_old_snapshot_without_offices_loads(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: offices, what villagers know of them and the id counter round-trip through a
    snapshot; a snapshot from before M3d (no such keys) loads with none."""
    ctx = engine(registry).context
    state = village(make_world)
    oid = created(
        ctx,
        state,
        replace(
            GUARD,
            stores=("s0",),
            permissions=(
                Permission("detain", max_hours=4.0),
                Permission("spend_communal", item="berries", limit=5, every_days=2),
            ),
        ),
    )
    assert offices.seat(ctx, state, oid, "a", None, None, EventSink(0)) is None
    for vid in "ab":
        offices.learn_office(state, vid, oid, "meeting", EventSink(0))
    data = state.to_dict()
    assert data["offices"][0]["permissions"] == [
        {"kind": "detain", "max_hours": 4.0},
        {"kind": "spend_communal", "item": "berries", "limit": 5, "every_days": 2},
    ]
    assert data["offices"][0]["holders"] == [
        {"villager": "a", "since_tick": 0, "term_end_tick": 2 * DAY}
    ]
    restored = WorldState.from_dict(data)
    assert restored.offices == state.offices
    assert restored.office_knowledge == state.office_knowledge == {"a": [oid], "b": [oid]}
    assert restored.next_office == 1
    assert restored.digest() == state.digest()
    for key in ("offices", "office_knowledge", "next_office"):
        del data[key]
    old = WorldState.from_dict(data)
    assert old.offices == {} and old.office_knowledge == {} and old.next_office == 0


@pytest.mark.req("REQ-SOC-018")
def test_office_memories_for_the_villager_concerned(registry: Registry) -> None:
    """AC3: a seat and its end are remembered by the villager concerned only."""
    seated = Event(
        3,
        0,
        "office_seated",
        {
            "office_id": "office-1",
            "villager": "a",
            "term_end_tick": None,
            "replaces": None,
            "meeting": "meeting-1",
            "office_name": "Guard",
        },
    )
    assert notable(seated, {}) == ("You were elected office-1 Guard.", ("a",))
    texts = {
        "term_end": "You left office-1 Guard (term ended).",
        "removed": "You left office-1 Guard (removed).",
        "resigned": "You left office-1 Guard (resigned).",
        "abolished": "You left office-1 Guard (office abolished).",
    }
    for reason, text in texts.items():
        data = {"office_id": "office-1", "villager": "a", "reason": reason, "office_name": "Guard"}
        assert notable(Event(3, 0, "office_vacated", data), {}) == (text, ("a",))
    config = AgentConfig()
    assert config.memory_importance["office_seated"] == 7
    assert config.memory_importance["office_vacated"] == 6


@pytest.mark.req("REQ-SOC-023")
def test_former_keeper_view_is_dropped_and_retaken(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: a holder who leaves an office stops keeping its stores (their view is dropped), so
    when re-elected they look afresh: what left the store in between (a successor's pay) is
    never found as a loss. Taking a store off the office drops its holders' views too."""
    eng = engine(registry)
    ctx = eng.context
    state = village(make_world)
    for vid in "abc":
        state.villagers[vid].pos = Coord(3, 0)
    oid = created(ctx, state, replace(GUARD, stores=("s0",), term_days=1))
    assert offices.seat(ctx, state, oid, "a", None, None, EventSink(0)) is None
    pay_ticks(ctx, state, range(1, DAY + 1))  # a paid; the term ends at DAY
    assert state.offices[oid].holders == ()
    assert "s0" not in state.store_seen.get("a", {})
    assert "s0" not in state.store_seen_at.get("a", {})
    assert offices.seat(ctx, state, oid, "b", None, None, EventSink(state.tick)) is None
    pay_ticks(ctx, state, range(DAY + 1, 2 * DAY + 1))  # b paid from s0
    assert offices.seat(ctx, state, oid, "a", None, None, EventSink(state.tick)) is None
    assert state.store_seen["a"]["s0"] == {"berries": 14}
    state.tick += 1
    events = eng.step(state, [Inspect("a", "s0")])[1]
    assert not of(events, "loss_discovered")
    assert offices.amend(ctx, state, oid, {"stores": []}, None, EventSink(state.tick)) is None
    assert "s0" not in state.store_seen["a"]
