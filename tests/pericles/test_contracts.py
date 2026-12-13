"""Contracts in core: recurring two-party agreements, judged each period from deliveries, with
auto-pay, the village as a party, termination and death (REQ-SOC-019)."""

from collections.abc import Callable, Sequence
from typing import Any

import pytest

from pericles.core import contracts
from pericles.core.buildings import Building, Ownership
from pericles.core.calendar import Calendar, Season
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import (
    ContractOutcome,
    ContractTerms,
    Converse,
    Deposit,
    GiftOutcome,
    Give,
    Intent,
    TerminateContract,
    TradeOutcome,
)
from pericles.core.inventory import Inventory
from pericles.core.offices import VILLAGE
from pericles.core.state import Villager, WorldState

MakeWorld = Callable[..., WorldState]
# 30-minute ticks, 8 a day
DAYS = Calendar(
    seasons=(Season("year", 100),),
    tick_minutes=30,
    day_minutes=240,
    sunrise_minute=0,
    sunset_minute=240,
)
DAY = DAYS.ticks_per_day
ROWS = tuple("." * 16 for _ in range(6))


def terms(
    gives: dict[str, int],
    gets: dict[str, int],
    period_days: int = 1,
    duration_days: int | None = None,
    notice_days: int | None = None,
    auto_pay: bool = False,
) -> ContractTerms:
    return ContractTerms(
        tuple(sorted(gives.items())),
        tuple(sorted(gets.items())),
        period_days,
        duration_days,
        notice_days,
        auto_pay,
    )


def of(events: Sequence[Event], kind: str) -> list[dict[str, Any]]:
    return [dict(e.data) for e in events if e.kind == kind]


def engine(registry: Registry, **cfg: Any) -> Engine:
    return Engine(registry, EngineConfig(calendar=DAYS, village_store_building="storehouse", **cfg))


def village(make_world: MakeWorld, wood: int = 5) -> WorldState:
    """Adults a (Ada) and b (Bram) side by side at (4,3)/(5,3); scripted c (Cora) at (6,3); a
    child k. A complete communal storehouse s0 at (0,0) holding `wood`, next to a; a's house z1
    at (12,0) and b's house z2 at (12,3), each empty; b lives in z2."""
    people = [
        Villager("a", "Ada", Coord(4, 3), model="m"),
        Villager("b", "Bram", Coord(5, 3), model="m"),
        Villager("c", "Cora", Coord(6, 3)),
        Villager("k", "Kit", Coord(7, 3), model="m", adult=False),
    ]
    state = make_world(ROWS, people)
    state.buildings["s0"] = Building(
        "s0",
        "storehouse",
        Coord(0, 0),
        Ownership("communal"),
        complete=True,
        storage=Inventory({"wood": wood} if wood else {}),
    )
    for ident, owner, origin in (("z1", "a", Coord(12, 0)), ("z2", "b", Coord(12, 3))):
        state.buildings[ident] = Building(
            ident, "house", origin, Ownership("personal", (owner,)), complete=True
        )
    state.villagers["b"].home = "z2"
    state.next_building = 3
    return state


def make(eng: Engine, state: WorldState, a: str, b: str, deal: ContractTerms) -> str:
    sink = EventSink(state.tick)
    assert contracts.make(eng.context, state, a, b, deal, "dialogue", sink) is None
    return f"contract-{state.next_contract}"


def step(eng: Engine, state: WorldState, *intents: Intent) -> list[Event]:
    _, events = eng.step(state, list(intents))
    return events


def run_to(eng: Engine, state: WorldState, tick: int) -> list[Event]:
    """Step with no intents through `tick` (inclusive); return the events of that last tick."""
    events: list[Event] = []
    while state.tick <= tick:
        events = step(eng, state)
    return events


def carry(state: WorldState, who: str, **items: int) -> None:
    for item, qty in items.items():
        state.villagers[who].inventory.items[item] = qty


def judged(events: Sequence[Event]) -> list[tuple[str, dict[str, Any]]]:
    """Payments and judgements, without the `parties` every judgement names (asserted by
    `test_judgements_and_terminations_name_the_parties`)."""
    return [
        (e.kind, {k: v for k, v in e.data.items() if k != "parties"})
        for e in events
        if e.kind in ("contract_fulfilled", "contract_breached", "contract_paid")
    ]


@pytest.mark.req("REQ-SOC-019")
def test_contract_made_in_dialogue(registry: Registry, make_world: MakeWorld) -> None:
    """AC1, AC2: an accepted `ContractOutcome` makes a contract with the proposer as party `a`;
    the record holds both obligations, period, start, end and termination terms. A bad offer
    is rejected alone and the rest of the conversation still applies."""
    eng = engine(registry)
    state = village(make_world)
    carry(state, "a", berries=3)
    deal = terms({"berries": 2}, {"wood": 1}, period_days=2, duration_days=3, notice_days=1)
    events = step(eng, state, Converse("a", "b", "dlg-1", (ContractOutcome("a", deal),)))
    record = {
        "id": "contract-1",
        "parties": ["a", "b"],
        "gives": {"a": {"berries": 2}, "b": {"wood": 1}},
        "period_days": 2,
        "start_tick": 0,
        "end_tick": 3 * DAY,
        "notice_days": 1,
        "auto_pay": False,
        "delivered": {"a": {}, "b": {}},
        "period": 1,
        "made_by": "dialogue",
    }
    assert of(events, "contract_made") == [{"contract": record}]
    assert state.contracts["contract-1"].to_dict() == record
    assert state.next_contract == 1
    # the partner may propose: they are party a
    events = step(
        eng, state, Converse("a", "b", "dlg-2", (ContractOutcome("b", terms({}, {"berries": 1})),))
    )
    made = of(events, "contract_made")[0]["contract"]
    assert (made["id"], made["parties"], made["gives"]) == (
        "contract-2",
        ["b", "a"],
        {"b": {}, "a": {"berries": 1}},
    )
    assert made["end_tick"] is None and made["start_tick"] == 1
    # a proposer outside the conversation, or bad terms, is rejected; the gift still happens
    events = step(
        eng,
        state,
        Converse(
            "a",
            "b",
            "dlg-3",
            (
                ContractOutcome("c", deal),
                ContractOutcome("a", terms({"berries": 1}, {}, period_days=0)),
                GiftOutcome("a", (("berries", 1),)),
            ),
        ),
    )
    assert of(events, "outcome_rejected") == [
        {"dialogue": "dlg-3", "outcome": "contract", "reason": "bad_party"},
        {"dialogue": "dlg-3", "outcome": "contract", "reason": "bad_period"},
    ]
    assert not of(events, "contract_made")
    assert len(of(events, "gift")) == 1
    assert sorted(state.contracts) == ["contract-1", "contract-2"]


@pytest.mark.req("REQ-SOC-019")
def test_contract_state_round_trips(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: contracts and the id counter are serialised and restored; an M3c snapshot without
    them loads with none."""
    eng = engine(registry)
    state = village(make_world)
    make(eng, state, "a", "b", terms({"berries": 2}, {"wood": 1}, duration_days=2))
    make(eng, state, "a", VILLAGE, terms({"berries": 1}, {}, notice_days=0, auto_pay=True))
    state.contracts["contract-1"].delivered["a"] = {"berries": 1}
    data = state.to_dict()
    assert [c["id"] for c in data["contracts"]] == ["contract-1", "contract-2"]
    assert data["contracts"][0]["delivered"] == {"a": {"berries": 1}, "b": {}}
    assert data["next_contract"] == 2
    again = WorldState.from_dict(data)
    assert again.to_dict() == data
    assert again.digest() == state.digest()
    del data["contracts"], data["next_contract"]
    old = WorldState.from_dict(data)
    assert not old.contracts and old.next_contract == 0


@pytest.mark.req("REQ-SOC-019")
def test_fulfilled_by_gifts(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: gifts and trades between the parties count towards the period, never beyond what is
    owed; at the period end each party is judged, and the next period starts afresh."""
    eng = engine(registry)
    state = village(make_world)
    carry(state, "a", berries=6)
    carry(state, "b", wood=3)
    cid = make(eng, state, "a", "b", terms({"berries": 2}, {"wood": 1}))
    step(eng, state, Give("a", "b", (("berries", 3),)))
    assert state.contracts[cid].delivered == {"a": {"berries": 2}, "b": {}}
    step(eng, state, Give("a", "c", (("berries", 1),)))  # not a party
    step(eng, state, Converse("a", "b", "d", (TradeOutcome((("berries", 1),), (("wood", 1),)),)))
    assert state.contracts[cid].delivered == {"a": {"berries": 2}, "b": {"wood": 1}}
    assert not judged(run_to(eng, state, DAY - 1))
    events = step(eng, state)  # tick 8: the first period ends
    assert judged(events) == [
        ("contract_fulfilled", {"contract_id": cid, "party": "a", "period": 1}),
        ("contract_fulfilled", {"contract_id": cid, "party": "b", "period": 1}),
    ]
    contract = state.contracts[cid]
    assert (contract.delivered, contract.period) == ({"a": {}, "b": {}}, 2)
    events = run_to(eng, state, 2 * DAY)
    assert [(kind, d["party"], d["period"]) for kind, d in judged(events)] == [
        ("contract_breached", "a", 2),
        ("contract_breached", "b", 2),
    ]


@pytest.mark.req("REQ-SOC-019")
def test_breached_with_shortfall(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a party who delivered less than owed is breached, with what was owed, delivered
    and short; a party owing nothing is fulfilled."""
    eng = engine(registry)
    state = village(make_world)
    carry(state, "a", berries=5)
    cid = make(eng, state, "a", "b", terms({"berries": 3, "wood": 1}, {}))
    step(eng, state, Give("a", "b", (("berries", 1),)))
    events = run_to(eng, state, DAY)
    assert judged(events) == [
        (
            "contract_breached",
            {
                "contract_id": cid,
                "party": "a",
                "period": 1,
                "owed": {"berries": 3, "wood": 1},
                "delivered": {"berries": 1},
                "shortfall": {"berries": 2, "wood": 1},
            },
        ),
        ("contract_fulfilled", {"contract_id": cid, "party": "b", "period": 1}),
    ]


@pytest.mark.req("REQ-SOC-019")
def test_no_transfer_without_auto_pay(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: without `auto_pay`, nothing owed moves at the period end, though the parties hold it."""
    eng = engine(registry)
    state = village(make_world)
    carry(state, "a", berries=5)
    carry(state, "b", wood=2)
    cid = make(eng, state, "a", "b", terms({"berries": 2}, {"wood": 1}))
    events = run_to(eng, state, DAY)
    assert not of(events, "contract_paid")
    assert [(k, d["party"], d["shortfall"]) for k, d in judged(events)] == [
        ("contract_breached", "a", {"berries": 2}),
        ("contract_breached", "b", {"wood": 1}),
    ]
    assert state.villagers["a"].inventory.items == {"berries": 5}
    assert state.villagers["b"].inventory.items == {"wood": 2}
    assert cid in state.contracts


@pytest.mark.req("REQ-SOC-019")
def test_auto_pay_moves_items(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: with `auto_pay`, each party pays what it still owes at the period end: carried items
    first, then its own stores; the receiver takes what it can carry, the rest goes to its home
    store. What is missing is a breach with a shortfall."""
    eng = engine(registry)
    state = village(make_world)
    carry(state, "a", berries=1)
    state.buildings["z1"].storage.items["berries"] = 2
    carry(state, "b", wood=15)  # 30 weight: b can carry nothing more
    cid = make(eng, state, "a", "b", terms({"berries": 3}, {"wood": 1}, auto_pay=True))
    events = run_to(eng, state, DAY)
    assert judged(events) == [
        ("contract_paid", {"contract_id": cid, "party": "a", "items": {"berries": 3}}),
        ("contract_paid", {"contract_id": cid, "party": "b", "items": {"wood": 1}}),
        ("contract_fulfilled", {"contract_id": cid, "party": "a", "period": 1}),
        ("contract_fulfilled", {"contract_id": cid, "party": "b", "period": 1}),
    ]
    assert state.villagers["a"].inventory.items == {"wood": 1}
    assert state.buildings["z1"].storage.items == {}
    assert state.villagers["b"].inventory.items == {"wood": 14}
    assert state.buildings["z2"].storage.items == {"berries": 3}
    # the next period a has nothing: no payment, a breach; b still pays
    events = run_to(eng, state, 2 * DAY)
    assert judged(events) == [
        ("contract_paid", {"contract_id": cid, "party": "b", "items": {"wood": 1}}),
        (
            "contract_breached",
            {
                "contract_id": cid,
                "party": "a",
                "period": 2,
                "owed": {"berries": 3},
                "delivered": {},
                "shortfall": {"berries": 3},
            },
        ),
        ("contract_fulfilled", {"contract_id": cid, "party": "b", "period": 2}),
    ]


@pytest.mark.req("REQ-SOC-019")
def test_auto_pay_partial_and_counts_deliveries(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: auto-pay pays only what is still owed after the period's deliveries, and what it
    finds; the rest is short."""
    eng = engine(registry)
    state = village(make_world)
    carry(state, "a", berries=2)
    cid = make(eng, state, "a", "b", terms({"berries": 4}, {}, auto_pay=True))
    step(eng, state, Give("a", "b", (("berries", 1),)))
    events = run_to(eng, state, DAY)
    assert judged(events) == [
        ("contract_paid", {"contract_id": cid, "party": "a", "items": {"berries": 1}}),
        (
            "contract_breached",
            {
                "contract_id": cid,
                "party": "a",
                "period": 1,
                "owed": {"berries": 4},
                "delivered": {"berries": 2},
                "shortfall": {"berries": 2},
            },
        ),
        ("contract_fulfilled", {"contract_id": cid, "party": "b", "period": 1}),
    ]
    assert state.villagers["b"].inventory.items == {"berries": 2}


@pytest.mark.req("REQ-SOC-019")
def test_deposit_counts_towards_village(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a deposit into the village store counts towards a villager's obligation to the
    village; a deposit elsewhere does not. The village always pays, from its store, first."""
    eng = engine(registry)
    state = village(make_world)
    state.villagers["a"].pos = Coord(1, 2)  # next to s0
    carry(state, "a", berries=6)
    cid = make(eng, state, "a", VILLAGE, terms({"berries": 2}, {"wood": 2}))
    step(eng, state, Deposit("a", "s0", "berries", 1))
    assert state.contracts[cid].delivered["a"] == {"berries": 1}
    contracts.credit_deposit(eng.context, state, "a", "z1", "berries", 5)  # not the store
    contracts.credit_deposit(eng.context, state, "b", "s0", "berries", 5)  # not a party
    assert state.contracts[cid].delivered == {"a": {"berries": 1}, VILLAGE: {}}
    step(eng, state, Deposit("a", "s0", "berries", 3))
    assert state.contracts[cid].delivered["a"] == {"berries": 2}
    events = run_to(eng, state, DAY)
    assert judged(events) == [
        ("contract_paid", {"contract_id": cid, "party": VILLAGE, "items": {"wood": 2}}),
        ("contract_fulfilled", {"contract_id": cid, "party": "a", "period": 1}),
        ("contract_fulfilled", {"contract_id": cid, "party": VILLAGE, "period": 1}),
    ]
    assert state.buildings["s0"].storage.items == {"wood": 3, "berries": 4}
    assert state.villagers["a"].inventory.items == {"berries": 2, "wood": 2}


@pytest.mark.req("REQ-SOC-019")
def test_auto_pay_to_village_fills_store(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a villager's auto-pay to the village goes into the village store."""
    eng = engine(registry)
    state = village(make_world, wood=0)
    carry(state, "a", berries=3)
    cid = make(eng, state, "a", VILLAGE, terms({"berries": 2}, {}, auto_pay=True))
    events = run_to(eng, state, DAY)
    assert judged(events)[0] == (
        "contract_paid",
        {"contract_id": cid, "party": "a", "items": {"berries": 2}},
    )
    assert state.buildings["s0"].storage.items == {"berries": 2}
    assert state.villagers["a"].inventory.items == {"berries": 1}


@pytest.mark.req("REQ-SOC-019")
def test_village_breach_without_store(registry: Registry, make_world: MakeWorld) -> None:
    """AC3 (Review Focus 2): what the village cannot place stays in its store and is a breach by
    the village; with no store, the village's whole obligation is short, and a villager's
    auto-pay to it finds nowhere to go."""
    eng = engine(registry)
    state = village(make_world)
    carry(state, "a", wood=14, berries=1)  # a can carry no more wood, and has no home
    cid = make(eng, state, "a", VILLAGE, terms({"berries": 1}, {"wood": 2}, auto_pay=True))
    short = {
        "contract_id": cid,
        "party": VILLAGE,
        "owed": {"wood": 2},
        "delivered": {},
        "shortfall": {"wood": 2},
    }
    events = run_to(eng, state, DAY)
    assert judged(events) == [
        ("contract_paid", {"contract_id": cid, "party": "a", "items": {"berries": 1}}),
        ("contract_fulfilled", {"contract_id": cid, "party": "a", "period": 1}),
        ("contract_breached", {**short, "period": 1}),
    ]
    assert state.buildings["s0"].storage.items == {"wood": 5, "berries": 1}
    # the store is gone: the village owes it all, and a's berries stay with a
    del state.buildings["s0"]
    state.villagers["a"].inventory.items = {"berries": 1}
    events = run_to(eng, state, 2 * DAY)
    assert judged(events) == [
        (
            "contract_breached",
            {
                "contract_id": cid,
                "party": "a",
                "period": 2,
                "owed": {"berries": 1},
                "delivered": {},
                "shortfall": {"berries": 1},
            },
        ),
        ("contract_breached", {**short, "period": 2}),
    ]
    assert state.villagers["a"].inventory.items == {"berries": 1}


@pytest.mark.req("REQ-SOC-019")
def test_terminate_at_will_and_with_notice(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: a party ends an at-will contract at once; with notice, it ends after the notice.
    Ending before the agreed end is `early`. Only a villager party may terminate; each
    termination names the tick it ends. A contract already ending by then (notice given, or its
    own end sooner) is refused `already_ending`, with no second `contract_terminated`. A
    contract that runs its course ends with `contract_ended`."""
    eng = engine(registry)
    state = village(make_world)
    deal = terms({"berries": 1}, {"wood": 1}, duration_days=3)
    at_will = make(eng, state, "a", "b", deal)
    notice = make(eng, state, "a", "b", terms({"berries": 1}, {}, notice_days=1))
    short = make(
        eng, state, "a", VILLAGE, terms({"berries": 1}, {}, duration_days=1, notice_days=2)
    )
    events = step(
        eng,
        state,
        TerminateContract("c", at_will, "x"),
        TerminateContract("a", "contract-9", "x"),
        TerminateContract("b", at_will, "no more"),
    )
    assert sorted((d["actor"], d["reason"]) for d in of(events, "intent_rejected")) == [
        ("a", "unknown_contract"),
        ("c", "not_party"),
    ]
    assert of(events, "contract_terminated") == [
        {
            "contract_id": at_will,
            "by": "b",
            "reason": "no more",
            "early": True,
            "parties": ["a", "b"],
            "end_tick": 0,
        }
    ]
    assert at_will not in state.contracts
    events = step(
        eng, state, TerminateContract("a", notice, "moving"), TerminateContract("b", short, "x")
    )
    assert of(events, "contract_terminated") == [
        {
            "contract_id": notice,
            "by": "a",
            "reason": "moving",
            "early": True,
            "parties": ["a", "b"],
            "end_tick": 1 + DAY,
        }
    ]
    assert [(d["actor"], d["reason"]) for d in of(events, "intent_rejected")] == [
        ("b", "not_party")
    ]
    assert state.contracts[notice].end_tick == 1 + DAY
    # ticks 2 and 3: notice on `notice` was given already; `short` ends at 8, before 3 + 16
    for contract in (notice, short):
        events = step(eng, state, TerminateContract("a", contract, "again"))
        assert not of(events, "contract_terminated")
        assert [(d["actor"], d["reason"]) for d in of(events, "intent_rejected")] == [
            ("a", "already_ending")
        ]
    assert state.contracts[notice].end_tick == 1 + DAY
    assert state.contracts[short].end_tick == DAY
    events = run_to(eng, state, DAY)
    assert of(events, "contract_ended") == [{"contract_id": short, "parties": ["a", VILLAGE]}]
    assert [(d["contract_id"], d["party"]) for d in of(events, "contract_breached")] == [
        (notice, "a"),
        (short, "a"),
    ]
    assert short not in state.contracts and notice in state.contracts
    events = step(eng, state)  # tick 9: the notice runs out
    assert of(events, "contract_ended") == [{"contract_id": notice, "parties": ["a", "b"]}]
    assert not state.contracts


@pytest.mark.req("REQ-SOC-019")
def test_notice_boundary_against_own_end(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: a 2-day contract with 1 day's notice may be terminated one tick before its notice
    would reach its own end (early, ending then); at exactly that tick it is `already_ending`."""
    eng = engine(registry)
    state = village(make_world)
    late = make(eng, state, "a", "b", terms({"berries": 1}, {}, duration_days=2, notice_days=1))
    soon = make(eng, state, "a", "b", terms({"berries": 1}, {}, duration_days=2, notice_days=1))
    run_to(eng, state, DAY - 2)
    events = step(eng, state, TerminateContract("a", late, "x"))  # tick DAY - 1
    assert [
        (d["contract_id"], d["early"], d["end_tick"]) for d in of(events, "contract_terminated")
    ] == [(late, True, 2 * DAY - 1)]
    events = step(eng, state, TerminateContract("b", soon, "x"))  # tick DAY: DAY + DAY == its end
    assert not of(events, "contract_terminated")
    assert [(d["actor"], d["reason"]) for d in of(events, "intent_rejected")] == [
        ("b", "already_ending")
    ]
    assert state.contracts[soon].end_tick == 2 * DAY


@pytest.mark.req("REQ-SOC-019")
def test_party_death_ends_contract(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: a party's death ends each of their contracts early, in id order; others go on."""
    eng = engine(registry)
    state = village(make_world)
    first = make(eng, state, "a", "b", terms({"berries": 1}, {}, duration_days=2))
    second = make(eng, state, "a", VILLAGE, terms({"berries": 1}, {}))
    other = make(eng, state, "b", VILLAGE, terms({"berries": 1}, {}))
    sink = EventSink(state.tick)
    eng.kill(state, "a", "test", sink)
    assert of(sink.events, "contract_terminated") == [
        {
            "contract_id": first,
            "by": "a",
            "reason": "died",
            "early": True,
            "parties": ["a", "b"],
            "end_tick": 0,
        },
        {
            "contract_id": second,
            "by": "a",
            "reason": "died",
            "early": True,
            "parties": ["a", VILLAGE],
            "end_tick": 0,
        },
    ]
    assert list(state.contracts) == [other]


@pytest.mark.req("REQ-SOC-019")
def test_scripted_cannot_contract(registry: Registry, make_world: MakeWorld) -> None:
    """AC1, AC2: each party must be a living adult with a model, or the village as party b;
    a scripted villager can neither offer nor accept a contract."""
    eng = engine(registry)
    ctx = eng.context
    state = village(make_world)
    deal = terms({"berries": 1}, {"wood": 1})
    problem = contracts.contract_problem
    assert problem(ctx, state, "a", "b", deal) is None
    assert problem(ctx, state, "a", VILLAGE, deal) is None
    for a, b in (("c", "a"), ("a", "c"), ("k", "a"), ("a", "k"), ("a", "z"), (VILLAGE, "a")):
        assert problem(ctx, state, a, b, deal) == "bad_party", (a, b)
    assert contracts.make(ctx, state, "c", "a", deal, "dialogue", EventSink(0)) == "bad_party"
    assert not state.contracts and state.next_contract == 0
    events = step(eng, state, Converse("b", "c", "d", (ContractOutcome("b", deal),)))
    assert of(events, "outcome_rejected") == [
        {"dialogue": "d", "outcome": "contract", "reason": "bad_party"}
    ]
    assert not state.contracts


@pytest.mark.req("REQ-SOC-019")
def test_contract_problem_catches_bad_terms(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: the parties differ, something is owed, items are known with qty at least 1, the
    period and duration are within their caps, and notice is not negative."""
    eng = engine(registry, max_contract_period_days=3, max_contract_duration_days=5)
    ctx = eng.context
    state = village(make_world)

    def problem(**kw: Any) -> str | None:
        base: dict[str, Any] = {"gives": {"berries": 1}, "gets": {}}
        base.update(kw)
        return contracts.contract_problem(ctx, state, "a", "b", terms(**base))

    assert contracts.contract_problem(ctx, state, "a", "a", terms({"berries": 1}, {})) == (
        "same_party"
    )
    assert problem(gives={}) == "bad_items"
    assert problem(gives={"unobtainium": 1}) == "bad_items"
    assert problem(gets={"wood": 0}) == "bad_items"
    assert problem(period_days=0) == "bad_period"
    assert problem(period_days=3) is None
    assert problem(period_days=4) == "bad_period"
    assert problem(duration_days=0) == "bad_duration"
    assert problem(duration_days=5) is None
    assert problem(duration_days=6) == "bad_duration"
    assert problem(period_days=2, duration_days=1) == "bad_duration"  # never judged
    assert problem(period_days=2, duration_days=2) is None
    assert problem(notice_days=-1) == "bad_notice"
    assert problem(notice_days=0) is None


@pytest.mark.req("REQ-SOC-019")
def test_contract_settings() -> None:
    """AC1: the caps on period and duration are settings of at least 1."""
    config = EngineConfig()
    assert (config.max_contract_period_days, config.max_contract_duration_days) == (7, 60)
    with pytest.raises(ValueError, match="max_contract_period_days must be at least 1"):
        EngineConfig(max_contract_period_days=0)
    with pytest.raises(ValueError, match="max_contract_duration_days must be at least 1"):
        EngineConfig(max_contract_duration_days=0)


@pytest.mark.req("REQ-SOC-019")
def test_auto_pay_never_draws_from_receivers_store(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: auto-pay between partners never takes from a store the receiver owns, so the
    receiver is never paid with their own goods: the period is a breach and nothing moves."""
    eng = engine(registry)
    state = village(make_world)
    state.villagers["a"].partner = "b"
    state.villagers["b"].partner = "a"
    state.buildings["z2"].storage.items["berries"] = 5  # b's house, which a may use
    cid = make(eng, state, "a", "b", terms({"berries": 2}, {}, auto_pay=True))
    events = run_to(eng, state, DAY)
    assert judged(events) == [
        (
            "contract_breached",
            {
                "contract_id": cid,
                "party": "a",
                "period": 1,
                "owed": {"berries": 2},
                "delivered": {},
                "shortfall": {"berries": 2},
            },
        ),
        ("contract_fulfilled", {"contract_id": cid, "party": "b", "period": 1}),
    ]
    assert state.buildings["z2"].storage.items == {"berries": 5}
    assert state.villagers["a"].inventory.items == {}
    assert state.villagers["b"].inventory.items == {}


@pytest.mark.req("REQ-SOC-019")
def test_judgements_and_terminations_name_the_parties(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3, AC4: each judgement and the end name both parties, party a first, so both can be
    told of them even once the contract has ended in the same tick."""
    eng = engine(registry)
    state = village(make_world)
    cid = make(eng, state, "b", VILLAGE, terms({"berries": 1}, {}, duration_days=1))
    events = run_to(eng, state, DAY)
    assert [(e.kind, e.data["party"], e.data["parties"]) for e in events if "party" in e.data] == [
        ("contract_breached", "b", ["b", VILLAGE]),
        ("contract_fulfilled", VILLAGE, ["b", VILLAGE]),
    ]
    assert of(events, "contract_ended") == [{"contract_id": cid, "parties": ["b", VILLAGE]}]
    assert cid not in state.contracts
