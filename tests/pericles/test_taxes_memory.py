"""What villagers remember of a tax taken (REQ-SOC-008 AC3)."""

from collections.abc import Callable

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.social import Social
from pericles.core.calendar import Calendar
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config

MakeWorld = Callable[..., WorldState]
CALENDAR: Calendar = default_config().calendar


def taxed(**changes: object) -> Event:
    data: dict[str, object] = {
        "law_id": "law-3",
        "version": 1,
        "payer": "a",
        "item": "berries",
        "qty": 2,
        "beneficiary": "village",
        "to": "s0",
        "carry": 0,
        "shortfall": 0,
    }
    data.update(changes)
    return Event(5, 0, "tax_collected", data)


def world(make_world: MakeWorld) -> WorldState:
    people = [
        Villager("a", "Ana", Coord(0, 0)),
        Villager("b", "Bo", Coord(1, 0)),  # next to Ana, an onlooker
        Villager("c", "Cy", Coord(30, 0)),
    ]
    return make_world(["." * 40] * 4, people)


def remembered(state: WorldState, event: Event) -> dict[str, list[str]]:
    social = Social()
    social.observe(state, [event], AgentConfig(), calendar=CALENDAR)
    return {vid: [m.text for m in social.memories.of(vid)] for vid in sorted(state.villagers)}


@pytest.mark.req("REQ-SOC-008")
def test_taxed_payer_remembers_it_and_no_one_else_does(make_world: MakeWorld) -> None:
    """AC3: the payer remembers the tax taken; a neighbour does not."""
    state = world(make_world)
    assert remembered(state, taxed()) == {
        "a": ["Ana paid 2 berries in tax under law-3 to the village."],
        "b": [],
        "c": [],
    }


@pytest.mark.req("REQ-SOC-008")
def test_office_holder_who_received_the_tax_remembers_it_too(make_world: MakeWorld) -> None:
    """AC3: an office holder who received the share remembers it as well."""
    state = world(make_world)
    found = remembered(state, taxed(beneficiary="office", to="c"))
    assert found["a"] == ["Ana paid 2 berries in tax under law-3 for the office."]
    assert found["c"] == found["a"]
    assert found["b"] == []


@pytest.mark.req("REQ-SOC-008")
def test_nothing_taken_is_not_remembered(make_world: MakeWorld) -> None:
    """AC3: a collection that moved nothing leaves no memory."""
    state = world(make_world)
    assert remembered(state, taxed(qty=0, carry=40)) == {"a": [], "b": [], "c": []}


@pytest.mark.req("REQ-SOC-008")
def test_holder_remembers_a_tax_that_went_into_their_home_store(make_world: MakeWorld) -> None:
    """AC3: when the share landed in the holder's home store (`to` is the store), its owner, the
    holder, still remembers it."""
    from pericles.core.buildings import Building, Ownership

    state = world(make_world)
    state.buildings["h0"] = Building(
        "h0", "storehouse", Coord(9, 0), Ownership("personal", ("c",)), complete=True
    )
    found = remembered(state, taxed(beneficiary="office", to="h0"))
    assert found["c"] == found["a"] == ["Ana paid 2 berries in tax under law-3 for the office."]
    assert found["b"] == []
