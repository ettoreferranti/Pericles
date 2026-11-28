from collections.abc import Callable

import pytest

from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import (
    Converse,
    GiftOutcome,
    Give,
    Intent,
    Outcome,
    PromiseOutcome,
)
from pericles.core.promises import Promise
from pericles.core.state import Villager, WorldState

MakeWorld = Callable[..., WorldState]
ROWS = ("......", "......")
DAY = EngineConfig().calendar.ticks_per_day


def world(
    make_world: MakeWorld, econ: Registry, a_has: dict[str, int], b_has: dict[str, int]
) -> WorldState:
    state = make_world(ROWS, [Villager("a", "Ada", Coord(0, 0)), Villager("b", "Bo", Coord(1, 0))])
    for vid, has in (("a", a_has), ("b", b_has)):
        for item, qty in has.items():
            state.villagers[vid].inventory.add(econ, item, qty)
    return state


def run(engine: Engine, state: WorldState, intents: list[Intent] | None = None) -> list[Event]:
    return engine.step(state, intents or [])[1]


def of(events: list[Event], kind: str) -> list[dict[str, object]]:
    return [dict(e.data) for e in events if e.kind == kind]


def promise(promisor: str, items: tuple[tuple[str, int], ...], due: int) -> PromiseOutcome:
    return PromiseOutcome(promisor, items, due)


def talk(*outcomes: Outcome) -> Converse:
    return Converse("a", "b", "I will pay you back", tuple(outcomes))


@pytest.mark.req("REQ-SOC-002")
def test_promise_records_terms_and_is_kept_when_gifts_cover_it(
    econ: Registry, make_world: MakeWorld
) -> None:
    """AC1: a promise records who owes what to whom and when; AC2: gifts delivered by the due
    tick (in parts, to the promisee only) keep it."""
    engine = Engine(econ)
    state = world(make_world, econ, {"wood": 4}, {})
    events = run(engine, state, [talk(promise("a", (("wood", 4),), 3))])
    assert of(events, "promise_made") == [
        {
            "id": "p0-a-0",
            "promisor": "a",
            "promisee": "b",
            "give": {"wood": 4},
            "due_tick": 3,
            "dialogue": "I will pay you back",
        }
    ]
    assert state.promises["p0-a-0"] == Promise("p0-a-0", "a", "b", (("wood", 4),), 0, 3, {})
    run(engine, state, [Give("a", "b", (("wood", 1),))])
    assert state.promises["p0-a-0"].delivered == {"wood": 1}
    run(engine, state, [Give("a", "b", (("wood", 3),))])
    events = run(engine, state)
    assert of(events, "promise_kept") == [{"id": "p0-a-0"}]
    assert not state.promises
    assert not of(run(engine, state), "promise_broken")


@pytest.mark.req("REQ-SOC-002")
def test_unpaid_promise_is_broken_at_its_due_tick_with_what_was_owed(
    econ: Registry, make_world: MakeWorld
) -> None:
    """AC2: at the due tick an unfulfilled promise is broken, recording delivered and owed."""
    engine = Engine(econ)
    state = world(make_world, econ, {"wood": 4}, {})
    run(engine, state, [talk(promise("a", (("berries", 2), ("wood", 3)), 2))])
    run(engine, state, [Give("a", "b", (("wood", 1),))])
    broken = of(run(engine, state), "promise_broken")
    assert broken == [
        {
            "id": "p0-a-0",
            "promisor": "a",
            "promisee": "b",
            "delivered": {"wood": 1},
            "owed": {"berries": 2, "wood": 2},
        }
    ]
    assert not state.promises


@pytest.mark.req("REQ-SOC-002")
@pytest.mark.parametrize(
    ("items", "due", "reason"),
    [
        ((("wood", 1),), 0, "due_not_future"),
        ((("wood", 1),), 7 * DAY + 1, "due_too_far"),
        ((("wood", 0),), 5, "bad_items"),
    ],
)
def test_promise_with_bad_terms_is_rejected(
    econ: Registry,
    make_world: MakeWorld,
    items: tuple[tuple[str, int], ...],
    due: int,
    reason: str,
) -> None:
    """AC1: a promise due beyond max_promise_days, not in the future, or with bad items is
    rejected and recorded nowhere."""
    state = world(make_world, econ, {}, {})
    events = run(Engine(econ), state, [talk(promise("a", items, due))])
    assert [e["reason"] for e in of(events, "promise_rejected")] == [reason]
    assert not of(events, "promise_made")
    assert not state.promises


@pytest.mark.req("REQ-SOC-002")
def test_promise_by_a_stranger_is_rejected(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: only a party to the conversation can promise."""
    state = world(make_world, econ, {}, {})
    events = run(Engine(econ), state, [talk(promise("z", (("wood", 1),), 5))])
    assert [e["reason"] for e in of(events, "promise_rejected")] == ["bad_party"]


@pytest.mark.req("REQ-ECO-004")
def test_a_loan_is_a_gift_then_a_promise_to_repay(econ: Registry, make_world: MakeWorld) -> None:
    """AC2: a loan is recorded as a promise with terms and due tick; repaying by a later plain
    Give keeps it. The lender's own gift does not count towards the borrower's promise."""
    engine = Engine(econ)
    state = world(make_world, econ, {"wood": 2}, {})
    loan = Converse(
        "a",
        "b",
        "lend me wood",
        (GiftOutcome("a", (("wood", 2),)), promise("b", (("wood", 2),), 2)),
    )
    events = run(engine, state, [loan])
    assert of(events, "gift") and of(events, "promise_made")
    made = state.promises["p0-b-0"]
    assert (made.promisor, made.promisee, made.give, made.due_tick) == ("b", "a", (("wood", 2),), 2)
    assert made.delivered == {}
    run(engine, state, [Give("b", "a", (("wood", 2),))])
    assert state.promises["p0-b-0"].delivered == {"wood": 2}
    assert of(run(engine, state), "promise_kept") == [{"id": "p0-b-0"}]


@pytest.mark.req("REQ-SOC-002")
def test_credit_goes_to_the_oldest_open_promise_first_and_only_up_to_what_is_owed(
    econ: Registry, make_world: MakeWorld
) -> None:
    """AC2: deliveries fill the oldest open promise from that giver to that receiver first, and
    never beyond what is owed."""
    engine = Engine(econ)
    state = world(make_world, econ, {"wood": 5}, {})
    run(engine, state, [talk(promise("a", (("wood", 1),), 50))])
    run(engine, state, [talk(promise("a", (("wood", 2),), 50))])
    run(engine, state, [Give("a", "b", (("wood", 2),))])
    assert state.promises["p0-a-0"].delivered == {"wood": 1}
    assert state.promises["p1-a-0"].delivered == {"wood": 1}


@pytest.mark.req("REQ-SOC-002")
def test_two_promises_by_one_promisor_in_a_tick_get_distinct_ids(
    econ: Registry, make_world: MakeWorld
) -> None:
    """AC1: ids stay unique when a promisor makes several promises in one tick."""
    state = world(make_world, econ, {}, {})
    run(
        Engine(econ),
        state,
        [talk(promise("a", (("wood", 1),), 5), promise("a", (("wood", 2),), 6))],
    )
    assert sorted(state.promises) == ["p0-a-0", "p0-a-1"]


@pytest.mark.req("REQ-SOC-002")
def test_dead_parties_void_promises(econ: Registry, make_world: MakeWorld) -> None:
    """AC2: a promise whose promisor or promisee has died closes void, neither kept nor broken."""
    engine = Engine(econ)
    state = world(make_world, econ, {}, {})
    run(engine, state, [talk(promise("a", (("wood", 1),), 50))])
    run(engine, state, [Converse("b", "a", "x", (promise("b", (("wood", 1),), 50),))])
    engine.kill(state, "a", "test", EventSink(state.tick))
    events = run(engine, state)
    assert sorted(of(events, "promise_void"), key=lambda e: str(e["id"])) == [
        {"id": "p0-a-0", "reason": "died:a"},
        {"id": "p1-b-0", "reason": "died:a"},
    ]
    assert not state.promises
    assert not of(events, "promise_broken")


@pytest.mark.req("REQ-SOC-002")
def test_promises_round_trip_and_old_snapshots_load_empty(
    econ: Registry, make_world: MakeWorld
) -> None:
    """AC1: promises survive a snapshot round trip; a snapshot without them loads as none."""
    state = world(make_world, econ, {"wood": 1}, {})
    run(Engine(econ), state, [talk(promise("a", (("wood", 1),), 5))])
    data = state.to_dict()
    assert WorldState.from_dict(data).promises == state.promises
    assert WorldState.from_dict(data).digest() == state.digest()
    old = {k: v for k, v in data.items() if k not in ("promises", "lessons")}
    assert WorldState.from_dict(old).promises == {}
