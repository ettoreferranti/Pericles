"""Plans name the store to take or eat from; the prompt lists the stores in sight (M3b)."""

from collections.abc import Callable

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.executor import Outcome, Progress, begin
from pericles.agents.plan import Plan, Step, catalog_for, check_plan, normalised, plan_schema
from pericles.agents.prompt import Situation, load_template, plan_messages
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.geometry import Coord
from pericles.core.intents import Eat, MoveTo, Take
from pericles.core.inventory import Inventory
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config

MakeWorld = Callable[..., WorldState]
Runner = Callable[..., tuple[Outcome, Progress]]
ROWS = ["." * 40] * 40
IDLE = Situation(("idle",), None, 0, None)


def view_of(registry: Registry, state: WorldState, **cfg: object) -> View:
    config = AgentConfig(**cfg)  # type: ignore[arg-type]
    ctx = Context.build(registry, default_config())
    return View(ctx, state, config, NodeIndex(state.nodes.values(), config.index_cell), {})


def village(registry: Registry, make_world: MakeWorld) -> WorldState:
    """Ada at (5,5); Cora's house (12 berries) is 6 tiles away, Dov's (3 wood) is far away."""
    ada = Villager("ada", "Ada", Coord(5, 5), needs={"hunger": 90.0})
    cora = Villager("cora", "Cora", Coord(30, 30))
    dov = Villager("dov", "Dov", Coord(35, 35))
    state = make_world(ROWS, [ada, cora, dov])
    near = Building("h1", "house", Coord(5, 11), Ownership("personal", ("cora",)), complete=True)
    near.storage.add(registry, "berries", 12)
    far = Building("h2", "house", Coord(30, 5), Ownership("personal", ("dov",)), complete=True)
    far.storage.add(registry, "wood", 3)
    state.buildings["h1"], state.buildings["h2"] = near, far
    return state


@pytest.mark.req("REQ-AGT-003")
def test_take_names_a_store(registry: Registry, make_world: MakeWorld, run: Runner) -> None:
    """REQ-AGT-003 AC1: a plan step `take berries` with a visible store as target passes
    `check_plan`, and the executor walks to that store and takes from it."""
    state = village(registry, make_world)
    catalog = catalog_for(view_of(registry, state), state.villagers["ada"])
    assert "h1" in catalog.targets["take"] and "h2" not in catalog.targets["take"]
    step = Step(action="take", target="h1", item="berries", qty=4)
    plan = Plan(goal="food", steps=(step,), reason="hungry")
    assert check_plan(plan, catalog, 6) is None
    assert normalised(plan) == plan  # the item is kept when a store is named
    ada = state.villagers["ada"]
    out, progress = run(state, "ada", step)
    assert isinstance(out.decision.intent, MoveTo)  # type: ignore[union-attr]
    ada.pos = Coord(5, 10)
    out, _ = run(state, "ada", step, progress)
    assert out.decision is not None and out.decision.intent == Take("ada", "h1", "berries", 4)
    ada.inventory.add(registry, "berries", 4)
    assert run(state, "ada", step, progress)[0].done


@pytest.mark.req("REQ-AGT-003")
def test_old_take_form_still_works(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-AGT-003 AC1: the item as the target is still valid, and `normalised` still moves a
    stray item there."""
    state = village(registry, make_world)
    state.buildings["s1"] = Building(
        "s1", "storehouse", Coord(6, 5), Ownership("communal"), complete=True
    )
    state.buildings["s1"].storage.add(registry, "wood", 5)
    catalog = catalog_for(view_of(registry, state), state.villagers["ada"])
    old = Plan(goal="g", steps=(Step(action="take", target="wood"),), reason="r")
    assert check_plan(old, catalog, 6) is None
    stray = Plan(goal="g", steps=(Step(action="take", item="wood"),), reason="r")
    assert normalised(stray).steps[0] == Step(action="take", target="wood")


@pytest.mark.req("REQ-AGT-003")
def test_store_target_rules(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-AGT-003 AC1: a store target outside sight is invalid, and `take` from a store needs
    an item."""
    state = village(registry, make_world)
    catalog = catalog_for(view_of(registry, state), state.villagers["ada"])

    def problem(step: Step) -> str | None:
        return check_plan(Plan(goal="g", steps=(step,), reason="r"), catalog, 6)

    assert problem(Step(action="take", target="h2", item="wood")) is not None
    assert "needs an item" in str(problem(Step(action="take", target="h1")))
    assert problem(Step(action="take", target="wood", item="berries")) is not None
    assert problem(Step(action="eat", target="h1", item="berries")) is None
    assert problem(Step(action="eat", target="h1", item="nope")) is not None
    enum = plan_schema(catalog, 100)["$defs"]["Step"]["properties"]["target"]["anyOf"][0]["enum"]
    assert "h1" in enum and "h2" not in enum


@pytest.mark.req("REQ-AGT-003")
def test_eat_fetches_from_the_named_store(
    registry: Registry, make_world: MakeWorld, run: Runner
) -> None:
    """REQ-AGT-003 AC1: `eat` with a store target fetches the food from that store, then eats."""
    state = village(registry, make_world)
    ada = state.villagers["ada"]
    ada.pos = Coord(5, 10)
    step = Step(action="eat", target="h1", item="berries")
    out, _ = run(state, "ada", step)
    assert out.decision is not None and isinstance(out.decision.intent, Take)
    assert out.decision.intent.building == "h1" and out.decision.intent.item == "berries"
    ada.inventory = Inventory({"berries": 2})
    out, _ = run(state, "ada", step)
    assert out.decision is not None and isinstance(out.decision.intent, Eat)


@pytest.mark.req("REQ-AGT-003")
def test_begin_counts_the_named_item(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-AGT-003 AC1: a take step measures progress against the item held, not the store id."""
    state = village(registry, make_world)
    ada = state.villagers["ada"]
    ada.inventory = Inventory({"berries": 3})
    assert begin(0, ada, Step(action="take", target="h1", item="berries")).base == 3


def prompt(registry: Registry, state: WorldState, **cfg: object) -> str:
    view = view_of(registry, state, **cfg)
    ada = state.villagers["ada"]
    template = load_template(view.config.plan_template)
    system, user = plan_messages(view, ada, IDLE, catalog_for(view, ada), template)
    return system.content + "\n" + user.content


@pytest.mark.req("REQ-AGT-002")
def test_visible_stores_in_prompt(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-AGT-002 AC2: stores within `store_sight_radius` are listed as plain facts;
    farther ones are not, and no line speaks of stealing, permission or ownership claims
    (anti-goal)."""
    state = village(registry, make_world)
    text = prompt(registry, state)
    section = text.split("## Stores you can see\n")[1].split("\n\n")[0]
    assert "- Cora's house: 12 berries (h1)" in section
    assert "Dov" not in section
    assert "h2" not in section
    lowered = section.lower()
    assert not any(word in lowered for word in ("steal", "allowed", "yours"))
    wide = prompt(registry, state, store_sight_radius=40)
    assert "Dov's house: 3 wood (h2)" in wide


@pytest.mark.req("REQ-AGT-002")
def test_visible_stores_are_sorted_by_distance(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-AGT-002 AC2: stores in sight come nearest first, with their contents."""
    state = village(registry, make_world)
    view = view_of(registry, state, store_sight_radius=40)
    ada = state.villagers["ada"]
    assert [b.id for b, _ in view.visible_stores(ada)] == ["h1", "h2"]
    assert dict(view.visible_stores(ada)[0][1]) == {"berries": 12}
