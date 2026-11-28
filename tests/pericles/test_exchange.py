from collections.abc import Callable

import pytest

from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.intents import (
    Converse,
    GiftOutcome,
    Give,
    Intent,
    Outcome,
    TradeOutcome,
)
from pericles.core.state import Activity, Villager, WorldState

MakeWorld = Callable[..., WorldState]
ROWS = ("......", "......")


def pair(
    make_world: MakeWorld, econ: Registry, a_has: dict[str, int], b_has: dict[str, int], bx: int = 1
) -> WorldState:
    state = make_world(ROWS, [Villager("a", "Ada", Coord(0, 0)), Villager("b", "Bo", Coord(bx, 0))])
    for vid, has in (("a", a_has), ("b", b_has)):
        for item, qty in has.items():
            state.villagers[vid].inventory.add(econ, item, qty)
    return state


def holdings(state: WorldState) -> dict[str, dict[str, object]]:
    return {vid: v.inventory.to_dict() for vid, v in state.villagers.items()}


def step(
    econ: Registry, state: WorldState, intent: Intent, config: EngineConfig | None = None
) -> list[Event]:
    return Engine(econ, config).step(state, [intent])[1]


def of(events: list[Event], kind: str) -> list[dict[str, object]]:
    return [dict(e.data) for e in events if e.kind == kind]


def talk(*outcomes: Outcome) -> Converse:
    return Converse("a", "b", "deal?", tuple(outcomes))


WOOD2_FOR_BERRIES6 = TradeOutcome((("wood", 2),), (("berries", 6),))


@pytest.mark.req("REQ-ECO-002")
def test_trade_swaps_both_bundles_atomically_and_records_rates(
    econ: Registry, make_world: MakeWorld
) -> None:
    """AC1: both bundles swap in one exchange; AC3: the event carries the implied rates."""
    state = pair(make_world, econ, {"wood": 2}, {"berries": 6})
    events = step(econ, state, talk(WOOD2_FOR_BERRIES6))
    assert state.villagers["a"].inventory.items == {"berries": 6}
    assert state.villagers["b"].inventory.items == {"wood": 2}
    assert of(events, "trade_executed") == [
        {
            "dialogue": "deal?",
            "a": "a",
            "b": "b",
            "a_gives": {"wood": 2},
            "b_gives": {"berries": 6},
            "rates": {"berries/wood": 0.333333, "wood/berries": 3.0},
        }
    ]
    assert list(of(events, "trade_executed")[0]["rates"]) == ["berries/wood", "wood/berries"]  # type: ignore[call-overload]


@pytest.mark.req("REQ-ECO-002")
@pytest.mark.parametrize(
    ("a_has", "b_has", "reason"),
    [
        ({"wood": 1}, {"berries": 6}, "missing:a:wood"),
        ({"wood": 2}, {"berries": 5}, "missing:b:berries"),
        ({"wood": 2, "berries": 56}, {"berries": 6}, "carry_limit:a"),
        ({"wood": 2}, {"berries": 6, "plank": 29}, "carry_limit:b"),
    ],
)
def test_trade_fails_with_nothing_moved_if_a_side_lacks_goods(
    econ: Registry,
    make_world: MakeWorld,
    a_has: dict[str, int],
    b_has: dict[str, int],
    reason: str,
) -> None:
    """AC2: a trade that cannot complete (lacking goods or a full carry) moves nothing."""
    state = pair(make_world, econ, a_has, b_has)
    before = state.to_dict()["villagers"]
    events = step(econ, state, talk(WOOD2_FOR_BERRIES6))
    assert state.to_dict()["villagers"] == before
    assert not of(events, "trade_executed")
    assert of(events, "trade_failed") == [
        {
            "dialogue": "deal?",
            "a": "a",
            "b": "b",
            "gives": {"wood": 2},
            "gets": {"berries": 6},
            "reason": reason,
        }
    ]


@pytest.mark.req("REQ-ECO-004")
def test_gift_and_give_move_items_one_way(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: a gift moves items one way, with a gift event, via Give or inside a conversation."""
    state = pair(make_world, econ, {"berries": 5}, {})
    events = step(econ, state, Give("a", "b", (("berries", 2),)))
    assert of(events, "gift") == [
        {"giver": "a", "receiver": "b", "items": {"berries": 2}, "dialogue": None}
    ]
    assert state.villagers["a"].inventory.items == {"berries": 3}
    assert state.villagers["b"].inventory.items == {"berries": 2}
    events = step(econ, state, talk(GiftOutcome("b", (("berries", 1),))))
    assert of(events, "gift") == [
        {"giver": "b", "receiver": "a", "items": {"berries": 1}, "dialogue": "deal?"}
    ]
    assert state.villagers["a"].inventory.items == {"berries": 4}
    assert state.villagers["b"].inventory.items == {"berries": 1}


@pytest.mark.req("REQ-ECO-004")
@pytest.mark.parametrize(
    ("intent", "reason"),
    [
        (Give("a", "zz", (("berries", 1),)), "target_gone"),
        (Give("a", "a", (("berries", 1),)), "target_gone"),
        (Give("a", "b", (("berries", 9),)), "missing_items"),
        (Give("a", "b", (("plank", 1),)), "missing_items"),
        (Give("a", "b", (("dragon", 1),)), "bad_items"),
        (Give("a", "b", (("berries", 0),)), "bad_items"),
        (Give("a", "b", (("berries", 1), ("berries", 1))), "bad_items"),
        (Give("a", "b", ()), "bad_items"),
    ],
)
def test_an_invalid_give_is_rejected_and_moves_nothing(
    econ: Registry, make_world: MakeWorld, intent: Intent, reason: str
) -> None:
    state = pair(make_world, econ, {"berries": 5}, {})
    before = state.to_dict()["villagers"]
    events = step(econ, state, intent)
    assert of(events, "intent_rejected")[0]["reason"] == reason
    assert state.to_dict()["villagers"] == before


@pytest.mark.req("REQ-ECO-004")
def test_give_respects_range_and_the_carry_limit(econ: Registry, make_world: MakeWorld) -> None:
    far = pair(make_world, econ, {"berries": 5}, {}, bx=4)
    assert (
        of(step(econ, far, Give("a", "b", (("berries", 1),))), "intent_rejected")[0]["reason"]
        == "too_far"
    )
    assert far.villagers["b"].inventory.items == {}
    wide = pair(make_world, econ, {"berries": 5}, {}, bx=4)
    step(econ, wide, Give("a", "b", (("berries", 1),)), EngineConfig(dialogue_radius=4))
    assert wide.villagers["b"].inventory.items == {"berries": 1}
    full = pair(make_world, econ, {"berries": 5}, {"plank": 30})
    assert (
        of(step(econ, full, Give("a", "b", (("berries", 1),))), "intent_rejected")[0]["reason"]
        == "carry_limit"
    )
    assert full.villagers["a"].inventory.items == {"berries": 5}


@pytest.mark.req("REQ-ECO-002")
@pytest.mark.parametrize("case", ["dead", "asleep", "far"])
def test_converse_with_a_partner_out_of_reach_is_rejected(
    econ: Registry, make_world: MakeWorld, case: str
) -> None:
    """Review focus 1: a partner who died, fell asleep or is beyond dialogue_radius when the
    engine runs the intent rejects the whole conversation, whatever its outcomes."""
    state = pair(make_world, econ, {"wood": 2}, {"berries": 6}, bx=4 if case == "far" else 1)
    if case == "dead":
        del state.villagers["b"]
    if case == "asleep":
        state.villagers["b"].activity = Activity("sleep", "sleep", None, 1.0, 0.0, 1.0)
    before = holdings(state)
    events = step(econ, state, talk(WOOD2_FOR_BERRIES6, GiftOutcome("a", (("wood", 1),))))
    assert of(events, "intent_rejected")[0]["reason"] == "partner_gone"
    assert not of(events, "trade_executed") and not of(events, "gift")
    assert holdings(state) == before


@pytest.mark.req("REQ-ECO-002")
def test_outcomes_run_in_list_order(econ: Registry, make_world: MakeWorld) -> None:
    """A gift then a trade that needs it both succeed; in reverse the trade fails."""
    state = pair(make_world, econ, {}, {"berries": 3, "wood": 2})
    gift = GiftOutcome("b", (("berries", 3),))
    trade = TradeOutcome((("berries", 3),), (("wood", 2),))
    events = step(econ, state, talk(gift, trade))
    assert [e.kind for e in events if e.kind in {"gift", "trade_executed"}] == [
        "gift",
        "trade_executed",
    ]
    assert state.villagers["a"].inventory.items == {"wood": 2}
    assert state.villagers["b"].inventory.items == {"berries": 3}
    state = pair(make_world, econ, {}, {"berries": 3, "wood": 2})
    events = step(econ, state, talk(trade, gift))
    assert [e.kind for e in events if e.kind in {"gift", "trade_failed"}] == [
        "trade_failed",
        "gift",
    ]


@pytest.mark.req("REQ-ECO-002")
def test_malformed_outcomes_fail_without_moving_anything(
    econ: Registry, make_world: MakeWorld
) -> None:
    state = pair(make_world, econ, {"wood": 2}, {"berries": 6})
    before = state.to_dict()["villagers"]
    events = step(
        econ,
        state,
        talk(
            TradeOutcome((("wood", 0),), (("berries", 6),)),
            GiftOutcome("zz", (("wood", 1),)),
            GiftOutcome("a", (("dragon", 1),)),
            GiftOutcome("a", (("wood", 3),)),
        ),
    )
    assert [r["reason"] for r in of(events, "trade_failed") + of(events, "gift_failed")] == [
        "bad_items",
        "bad_giver",
        "bad_items",
        "missing:a:wood",
    ]
    assert state.to_dict()["villagers"] == before
