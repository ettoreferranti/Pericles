from collections.abc import Callable

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.executor import Outcome, Progress
from pericles.agents.plan import Step
from pericles.agents.view import View
from pericles.core.buildings import Building, Ownership, may_use
from pericles.core.content.registry import Registry
from pericles.core.events import EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import MoveTo, PlaceBuilding
from pericles.core.inventory import Inventory
from pericles.core.lifecycle import die
from pericles.core.state import Villager, WorldState

MakeWorld = Callable[..., WorldState]
Runner = Callable[..., tuple[Outcome, Progress]]
ViewOf = Callable[..., View]


def _store(bid: str, at: Coord, ownership: Ownership) -> Building:
    return Building(bid, "storehouse", at, ownership, complete=True, storage=Inventory())


@pytest.mark.req("REQ-SOC-023")
def test_partner_may_use_household_store(
    registry: Registry, make_world: MakeWorld, rows: list[str]
) -> None:
    """AC1: a store is usable by its owner, the owner's current partner and, if communal, all."""
    ada = Villager("ada", "Ada", Coord(2, 2), partner="bo")
    bo = Villager("bo", "Bo", Coord(3, 2), partner="ada")
    cy = Villager("cy", "Cy", Coord(4, 2))
    state = make_world(rows, [ada, bo, cy])
    mine = _store("b1", Coord(8, 8), Ownership("personal", ("ada",)))
    commons = _store("b2", Coord(10, 8), Ownership("communal"))
    assert may_use(ada, mine, state)
    assert may_use(bo, mine, state)
    assert may_use(cy, commons, state)
    assert not may_use(cy, mine, state)
    # the couple ends: the ex-partner no longer qualifies
    bo.partner = ada.partner = None
    assert not may_use(bo, mine, state)
    assert may_use(ada, mine, state)


@pytest.mark.req("REQ-SOC-023")
def test_ex_partner_loses_store_when_owner_dies(
    registry: Registry, make_world: MakeWorld, rows: list[str], view_of: ViewOf
) -> None:
    """AC1: once the owner dies the surviving partner is no longer treated as a household member
    of the dead owner's store (the estate passes by inheritance, not by partnership)."""
    ada = Villager("ada", "Ada", Coord(2, 2), partner="bo")
    bo = Villager("bo", "Bo", Coord(3, 2), partner="ada")
    state = make_world(rows, [ada, bo])
    mine = _store("b1", Coord(8, 8), Ownership("personal", ("ada",)))
    state.buildings["b1"] = mine
    view = view_of(state)
    die(view.ctx, state, "ada", "test", EventSink(state.tick))
    assert bo.partner is None
    # a stale snapshot of the store still owned by the dead villager gives bo nothing via ada
    stale = _store("b9", Coord(8, 9), Ownership("personal", ("ada",)))
    assert not may_use(bo, stale, state)


@pytest.mark.req("REQ-SOC-023")
def test_owners_also_use_communal_stores(
    registry: Registry, make_world: MakeWorld, rows: list[str], view_of: ViewOf
) -> None:
    """AC1: an owner of a personal store gets their own store first, then the communal ones."""
    ada = Villager("ada", "Ada", Coord(2, 2))
    state = make_world(rows, [ada])
    state.buildings["b1"] = _store("b1", Coord(12, 12), Ownership("personal", ("ada",)))
    state.buildings["b2"] = _store("b2", Coord(3, 2), Ownership("communal"))
    state.buildings["b3"] = _store("b3", Coord(5, 5), Ownership("personal", ("zed",)))
    usable = view_of(state)._usable_stores(ada)
    assert [b.id for b in usable] == ["b1", "b2"]


@pytest.mark.req("REQ-SOC-023")
def test_personal_house_belongs_to_builder(
    registry: Registry, make_world: MakeWorld, run: Runner, rows: list[str]
) -> None:
    """AC1: house_ownership "personal" places houses owned by the builder; default is communal."""
    ada = Villager("ada", "Ada", Coord(8, 8), inventory=Inventory({"wood": 10, "stone": 4}))
    state = make_world(rows, [ada])
    step = Step(action="build", target="house")
    for setting, expected in (("personal", "personal"), ("communal", "communal")):
        config = AgentConfig(house_ownership=setting)
        out, _ = run(state, "ada", step, config=config)
        intent = out.decision.intent  # type: ignore[union-attr]
        if isinstance(intent, MoveTo):
            ada.pos = intent.target
            out, _ = run(state, "ada", step, config=config)
            intent = out.decision.intent  # type: ignore[union-attr]
        assert isinstance(intent, PlaceBuilding) and intent.ownership == expected
    assert AgentConfig().house_ownership == "communal"
    with pytest.raises(ValueError, match="house_ownership"):
        AgentConfig(house_ownership="shared")


@pytest.mark.req("REQ-SOC-023")
def test_partner_usable_stores_household_first_then_communal(
    registry: Registry, make_world: MakeWorld, rows: list[str], view_of: ViewOf
) -> None:
    """AC1: an owner's current partner gets the household store then the communal one; a
    stranger and an ex-partner get only the communal one."""
    ada = Villager("ada", "Ada", Coord(2, 2), partner="bo")
    bo = Villager("bo", "Bo", Coord(3, 2), partner="ada")
    cy = Villager("cy", "Cy", Coord(4, 2))
    state = make_world(rows, [ada, bo, cy])
    state.buildings["b1"] = _store("b1", Coord(12, 12), Ownership("personal", ("ada",)))
    state.buildings["b2"] = _store("b2", Coord(3, 3), Ownership("communal"))
    assert [b.id for b in view_of(state)._usable_stores(bo)] == ["b1", "b2"]
    assert [b.id for b in view_of(state)._usable_stores(cy)] == ["b2"]
    bo.partner = ada.partner = None
    assert [b.id for b in view_of(state)._usable_stores(bo)] == ["b2"]
