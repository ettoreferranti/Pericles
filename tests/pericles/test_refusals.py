from collections.abc import Callable

import pytest

from pericles.agents.dialogue import NO_REASON, Talk, Terms, Turn, apply_turn
from pericles.agents.view import View
from pericles.core.geometry import Coord
from pericles.core.state import Villager, WorldState

MakeWorld = Callable[..., WorldState]


@pytest.fixture
def view(make_world: MakeWorld, view_of: Callable[..., View]) -> View:
    state = make_world(
        ("......",), [Villager("a", "Ada", Coord(0, 0)), Villager("b", "Bo", Coord(1, 0))]
    )
    return view_of(state)


def offer() -> Turn:
    return Turn(
        say="Wood for berries?", intent="offer", terms=Terms(give={"wood": 1}, get={"berries": 2})
    )


@pytest.mark.req("REQ-SOC-014")
def test_refusals_name_target_and_reason(view: View) -> None:
    """AC1: declining a dialogue, refusing help and refusing a trade each name target and reason."""
    declined = Talk("t1", "a", "b")
    apply_turn(declined, "b", Turn(say="Not now.", intent="leave"), view)
    helped = Talk("t2", "a", "b")
    apply_turn(helped, "b", Turn(say="Find your own.", intent="refuse_help"), view)
    traded = Talk("t3", "a", "b")
    apply_turn(traded, "a", offer(), view)
    apply_turn(traded, "b", Turn(say="Too dear.", intent="reject"), view)
    seen = {k: d for t in (declined, helped, traded) for k, d in t.notes}
    assert seen == {
        "dialogue_declined": {"actor": "b", "target": "a", "reason": "Not now."},
        "help_refused": {"actor": "b", "target": "a", "reason": "Find your own."},
        "trade_refused": {"actor": "b", "target": "a", "reason": "Too dear."},
    }


@pytest.mark.req("REQ-SOC-014")
def test_a_blank_reason_gets_a_fixed_code(view: View) -> None:
    """AC1: a refusal whose speech is only whitespace still states a reason (a fixed code)."""
    t = Talk("t1", "a", "b")
    apply_turn(t, "b", Turn(say="  \n ", intent="refuse_help"), view)
    assert t.notes == [("help_refused", {"actor": "b", "target": "a", "reason": NO_REASON})]


@pytest.mark.req("REQ-SOC-014")
def test_rejecting_something_other_than_a_trade_is_not_a_trade_refusal(view: View) -> None:
    """AC1: only a rejected trade offer is a trade refusal."""
    t = Talk("t1", "a", "b")
    apply_turn(t, "a", Turn(say="A gift.", intent="offer", terms=Terms(give={"wood": 1})), view)
    apply_turn(t, "b", Turn(say="No.", intent="reject"), view)
    assert t.notes == []


@pytest.mark.req("REQ-SOC-014")
def test_withdrawing_your_own_offer_is_not_a_refusal(view: View) -> None:
    """AC1: only the partner refuses a trade offer; withdrawing your own is no refusal."""
    t = Talk("t1", "a", "b")
    apply_turn(t, "a", offer(), view)
    apply_turn(t, "a", Turn(say="Never mind.", intent="reject"), view)
    assert t.notes == []
    apply_turn(t, "b", offer(), view)
    apply_turn(t, "a", Turn(say="No.", intent="reject"), view)
    assert t.notes == [("trade_refused", {"actor": "a", "target": "b", "reason": "No."})]
