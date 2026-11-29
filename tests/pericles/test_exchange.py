from collections.abc import Callable

import pytest

from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event
from pericles.core.exchange import rates
from pericles.core.geometry import Coord
from pericles.core.intents import (
    Converse,
    CoupleOutcome,
    GiftOutcome,
    Give,
    Intent,
    Outcome,
    Sleep,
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


@pytest.mark.req("REQ-ECO-002")
@pytest.mark.parametrize(
    ("a_has", "b_has", "trade", "reason"),
    [
        # Ada is exactly full (15 wood = 30): 1 wood out (2) frees room for 2 planks in (2).
        ({"wood": 15}, {"plank": 2}, TradeOutcome((("wood", 1),), (("plank", 2),)), None),
        (
            {"wood": 15},
            {"plank": 3},
            TradeOutcome((("wood", 1),), (("plank", 3),)),
            "carry_limit:a",
        ),
        # Bo is exactly full (14 wood + 2 planks = 30): 2 planks out (2) make room for 1 wood.
        (
            {"wood": 2},
            {"wood": 14, "plank": 2},
            TradeOutcome((("wood", 1),), (("plank", 2),)),
            None,
        ),
        (
            {"wood": 2},
            {"wood": 14, "plank": 2},
            TradeOutcome((("wood", 2),), (("plank", 2),)),
            "carry_limit:b",
        ),
        # Both lack goods: the initiator's gap is reported first.
        ({}, {}, WOOD2_FOR_BERRIES6, "missing:a:wood"),
        # One side lacks goods, the other is full: the missing goods are reported.
        (
            {"wood": 2, "berries": 56},
            {"berries": 5},
            WOOD2_FOR_BERRIES6,
            "missing:b:berries",
        ),
        # Both sides full: the initiator's carry limit is reported first.
        (
            {"wood": 2, "berries": 56},
            {"berries": 6, "plank": 29},
            WOOD2_FOR_BERRIES6,
            "carry_limit:a",
        ),
    ],
)
def test_a_trade_counts_the_weight_each_side_frees_and_reports_reasons_in_order(
    econ: Registry,
    make_world: MakeWorld,
    a_has: dict[str, int],
    b_has: dict[str, int],
    trade: TradeOutcome,
    reason: str | None,
) -> None:
    """AC2: carry limits are checked after the outgoing bundle leaves; missing goods are
    reported before carry limits, and the initiator before the partner."""
    state = pair(make_world, econ, a_has, b_has)
    events = step(econ, state, talk(trade))
    if reason is None:
        assert of(events, "trade_executed") and not of(events, "trade_failed")
    else:
        assert [f["reason"] for f in of(events, "trade_failed")] == [reason]
        assert not of(events, "trade_executed")


@pytest.mark.req("REQ-ECO-004")
def test_a_conversation_gift_to_a_full_receiver_fails(
    econ: Registry, make_world: MakeWorld
) -> None:
    """AC1: a gift that would exceed the receiver's carry limit fails and moves nothing."""
    state = pair(make_world, econ, {"berries": 5}, {"plank": 30})
    before = holdings(state)
    events = step(econ, state, talk(GiftOutcome("a", (("berries", 1),))))
    assert of(events, "gift_failed") == [
        {
            "giver": "a",
            "receiver": "b",
            "items": {"berries": 1},
            "dialogue": "deal?",
            "reason": "carry_limit:b",
        }
    ]
    assert not of(events, "gift")
    assert holdings(state) == before


@pytest.mark.req("REQ-ECO-002")
def test_converse_with_oneself_is_rejected(econ: Registry, make_world: MakeWorld) -> None:
    state = pair(make_world, econ, {"wood": 2}, {})
    events = step(econ, state, Converse("a", "a", "hm", (GiftOutcome("a", (("wood", 1),)),)))
    assert of(events, "intent_rejected")[0]["reason"] == "partner_gone"
    assert not of(events, "gift")


@pytest.mark.req("REQ-ECO-002")
def test_dialogue_distance_is_manhattan_across_both_axes(
    econ: Registry, make_world: MakeWorld
) -> None:
    """Review focus 1: (1, 2) is 3 tiles away, within radius 3; (2, 2) is 4, beyond it."""
    for pos, ok in ((Coord(1, 2), True), (Coord(2, 2), False)):
        state = pair(make_world, econ, {"wood": 2}, {"berries": 6})
        state.villagers["b"].pos = pos
        events = step(econ, state, talk(WOOD2_FOR_BERRIES6))
        assert bool(of(events, "trade_executed")) is ok
        assert bool(of(events, "intent_rejected")) is not ok


@pytest.mark.req("REQ-ECO-002")
def test_rates_cover_every_pair_in_sorted_order() -> None:
    """AC3: each item of one bundle is rated against each item of the other, both ways."""
    result = rates((("plank", 4), ("wood", 2)), (("berries", 6), ("seed", 8)))
    assert list(result) == sorted(result)
    assert result == {
        "berries/plank": 0.666667,
        "berries/wood": 0.333333,
        "plank/berries": 1.5,
        "plank/seed": 2.0,
        "seed/plank": 0.5,
        "seed/wood": 0.25,
        "wood/berries": 3.0,
        "wood/seed": 4.0,
    }


@pytest.mark.req("REQ-ECO-002")
@pytest.mark.parametrize("other", ["sleep", "give"])
def test_converse_runs_before_the_partners_own_intent(
    econ: Registry, make_world: MakeWorld, other: str
) -> None:
    """AC1 (ADR-0020 amendment): an agreement runs against the state the dialogue saw, so a
    partner's same-tick sleep or give cannot void it; across many shuffles it always lands."""
    for seed in range(16):
        state = pair(make_world, econ, {"wood": 2}, {"berries": 6})
        state.rng.seed(seed)
        own: Intent = Sleep("b") if other == "sleep" else Give("b", "a", (("berries", 6),))
        events = Engine(econ).step(state, [own, talk(WOOD2_FOR_BERRIES6)])[1]
        assert of(events, "trade_executed"), seed
        rejected = [r for r in of(events, "intent_rejected") if r["intent"] == "converse"]
        assert not rejected and not of(events, "trade_failed")
        assert state.villagers["a"].inventory.count("wood") == 0


@pytest.mark.req("REQ-SOC-003")
@pytest.mark.parametrize(
    ("a_sex", "b_sex"), [("female", "female"), ("male", "male"), (None, "male")]
)
def test_a_couple_by_agreement_needs_a_compatible_pair(
    econ: Registry, make_world: MakeWorld, a_sex: str | None, b_sex: str
) -> None:
    """ADR-0015 section 6 holds for a couple formed in dialogue: exactly one has the bearing
    sex, or the pairing fails as `couple_failed` and nobody is partnered."""
    state = make_world(
        ROWS,
        [
            Villager("a", "Ada", Coord(0, 0), sex=a_sex),
            Villager("b", "Bo", Coord(1, 0), sex=b_sex),
        ],
    )
    events = step(econ, state, talk(CoupleOutcome()))
    assert of(events, "couple_failed") == [{"dialogue": "deal?", "reason": "incompatible"}]
    assert of(events, "couple_formed") == []
    assert (state.villagers["a"].partner, state.villagers["b"].partner) == (None, None)
