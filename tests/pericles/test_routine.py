from collections.abc import Callable
from dataclasses import replace

import pytest

from pericles.agents.config import AgentConfig, RoutineConfig
from pericles.agents.executor import FULL_CARRY
from pericles.agents.plan import Catalog, Plan, Step
from pericles.agents.routine import Routine, routine
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.geometry import Coord
from pericles.core.inventory import Inventory
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config

MakeWorld = Callable[..., WorldState]
ROWS = ["." * 12] * 12
FOOD = {"berries": 3}


# The standing-job rule is off by default (ADR-0021 Amendment 2); its tests switch it on.
STANDING = AgentConfig(routine=RoutineConfig(repeatable=("gather", "craft")))


def view_of(registry: Registry, state: WorldState, config: AgentConfig | None = None) -> View:
    config = config or AgentConfig()
    ctx = Context.build(registry, default_config())
    return View(ctx, state, config, NodeIndex(state.nodes.values(), config.index_cell), {})


def setup(
    registry: Registry,
    make_world: MakeWorld,
    needs: dict[str, float] | None = None,
    config: AgentConfig | None = None,
    carried: dict[str, int] | None = None,
) -> tuple[View, Villager]:
    villager = Villager(
        "ada",
        "Ada",
        Coord(1, 1),
        sex="female",
        needs=needs or {},
        inventory=Inventory(carried or {}),
    )
    return view_of(registry, make_world(ROWS, [villager]), config), villager


def catalog(unavailable: dict[str, str] | None = None) -> Catalog:
    return Catalog({"gather": ("wood",), "craft": ("saw_planks",)}, unavailable or {}, ("wood",))


def gather_wood() -> Plan:
    return Plan(goal="chop", steps=(Step(action="gather", target="wood"),), reason="r")


def ask(
    view: View,
    villager: Villager,
    triggers: tuple[str, ...],
    cat: Catalog | None = None,
    last: Plan | None = None,
    failure: str | None = None,
    in_row: int = 0,
) -> Routine | None:
    return routine(view, villager, triggers, cat or catalog(), last, failure, in_row)


@pytest.mark.req("REQ-AGT-012")
def test_need_with_relief_gives_one_step_plan(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a need past act_at with an available relief gets a one-step plan; the larger excess
    wins."""
    view, ada = setup(registry, make_world, {"hunger": 60.0}, carried=FOOD)
    got = ask(view, ada, ("need",))
    assert got is not None and got.rule == "need"
    assert got.plan.steps == (Step(action="eat"),)
    assert got.plan.goal == "relieve eat"
    assert got.plan.reason == "routine"
    # idle with a need past act_at counts too
    assert ask(view, ada, ("idle",)) is not None
    # sleep has the larger excess (90 - 75 = 15 against 60 - 50 = 10)
    view, ada = setup(registry, make_world, {"hunger": 60.0, "fatigue": 90.0}, carried=FOOD)
    got = ask(view, ada, ("need",))
    assert got is not None and got.plan.steps == (Step(action="sleep"),)
    # idle with no need past act_at is not a need decision
    view, ada = setup(registry, make_world, {"hunger": 10.0})
    assert ask(view, ada, ("idle",)) is None


@pytest.mark.req("REQ-AGT-012")
def test_need_relief_unavailable_goes_to_llm(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: when the relief is not possible now the decision goes to the LLM."""
    view, ada = setup(registry, make_world, {"hunger": 60.0}, carried=FOOD)
    assert ask(view, ada, ("need",), catalog({"eat": "no"})) is None


@pytest.mark.req("REQ-AGT-012")
def test_eat_routine_needs_food_at_hand(
    registry: Registry, make_world: MakeWorld, store: Callable[..., Building]
) -> None:
    """AC1: a routine eat plan is made only when food is carried or in a usable store; with
    none the request goes to the LLM."""
    hungry = {"hunger": 60.0}
    view, ada = setup(registry, make_world, hungry)
    assert ask(view, ada, ("need",)) is None
    view, ada = setup(registry, make_world, hungry, carried=FOOD)
    got = ask(view, ada, ("need",))
    assert got is not None and got.plan.steps == (Step(action="eat"),)
    villager = Villager("ada", "Ada", Coord(1, 1), sex="female", needs=hungry)
    state = make_world(ROWS, [villager])
    state.buildings["s1"] = store("s1", Coord(2, 2), {"berries": 10})
    got = ask(view_of(registry, state), villager, ("need",))
    assert got is not None and got.plan.steps == (Step(action="eat"),)
    state.buildings["s1"] = store("s1", Coord(2, 2), {"wood": 10})
    assert ask(view_of(registry, state), villager, ("need",)) is None


@pytest.mark.req("REQ-AGT-012")
def test_full_carry_failure_gives_store(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a step that failed for a full load gets a store plan with the old goal."""
    view, ada = setup(registry, make_world)
    failure = f"{FULL_CARRY} wood"
    got = ask(view, ada, ("step_failed",), last=gather_wood(), failure=failure)
    assert got is not None and got.rule == "full_carry"
    assert got.plan.steps == (Step(action="store"),)
    assert got.plan.goal == "chop"
    got = ask(view, ada, ("step_failed",), failure=failure)
    assert got is not None and got.plan.goal == "make room"
    assert ask(view, ada, ("step_failed",), failure="no wood source within reach") is None
    assert ask(view, ada, ("step_failed",), failure=None) is None


@pytest.mark.req("REQ-AGT-012")
def test_standing_job_repeats_work_then_store(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: an idle villager repeats its last LLM work step and stores the output."""
    view, ada = setup(registry, make_world, config=STANDING)
    got = ask(view, ada, ("idle",), last=gather_wood())
    assert got is not None and got.rule == "standing_job"
    assert got.plan.steps == (
        Step(action="gather", target="wood"),
        Step(action="store", target="wood"),
    )
    assert got.plan.goal == "chop"
    assert got.plan.reason == "routine"
    assert ask(view, ada, ("idle", "step_completed"), last=gather_wood()) is not None
    craft = Plan(goal="saws", steps=(Step(action="craft", target="saw_planks"),), reason="r")
    got = ask(view, ada, ("idle",), last=craft)
    assert got is not None
    assert got.plan.steps[1] == Step(action="store", target="plank")
    # a recipe with several outputs stores without a target
    multi = dict(registry.recipes)
    multi["saw_planks"] = multi["saw_planks"].model_copy(
        update={"outputs": {"plank": 3, "wood": 1}}
    )
    view2 = view_of(replace(registry, recipes=multi), view.state, STANDING)
    got = ask(view2, ada, ("idle",), last=craft)
    assert got is not None and got.plan.steps[1] == Step(action="store")


@pytest.mark.req("REQ-AGT-012")
def test_standing_job_needs_a_still_valid_target(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a target that has left the catalog, or an unavailable action, hands off to the LLM."""
    view, ada = setup(registry, make_world, config=STANDING)
    gone = Catalog({"gather": ("stone",)}, {}, ())
    assert ask(view, ada, ("idle",), gone, gather_wood()) is None
    blocked = catalog({"gather": "no"})
    assert ask(view, ada, ("idle",), blocked, gather_wood()) is None
    assert ask(view, ada, ("idle",), last=None) is None


@pytest.mark.req("REQ-AGT-012")
def test_social_and_periodic_go_to_the_llm(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: social work, periodic and dialogue triggers are never routine."""
    view, ada = setup(registry, make_world)
    for action in ("talk", "give", "court"):
        social = Plan(goal="g", steps=(Step(action=action, target="bob", item="wood"),), reason="r")
        assert ask(view, ada, ("idle",), last=social) is None
    view, ada = setup(registry, make_world, {"hunger": 60.0}, carried=FOOD)
    assert ask(view, ada, ("periodic",)) is None
    assert ask(view, ada, ("periodic", "need")) is None
    assert ask(view, ada, ("dialogue",)) is None
    assert ask(view, ada, ("dialogue", "need")) is None


@pytest.mark.req("REQ-AGT-012")
def test_max_in_row_forces_an_llm_ask(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: after max_in_row routine plans the next decision goes to the LLM."""
    view, ada = setup(registry, make_world, {"hunger": 60.0}, carried=FOOD)
    limit = view.config.routine.max_in_row
    assert ask(view, ada, ("need",), in_row=limit - 1) is not None
    assert ask(view, ada, ("need",), in_row=limit) is None
    assert ask(view, ada, ("need",), in_row=limit + 1) is None


@pytest.mark.req("REQ-AGT-012")
def test_routine_disabled_always_none(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: with the routine tier off every decision goes to the LLM."""
    off = AgentConfig(routine=RoutineConfig(enabled=False))
    view, ada = setup(registry, make_world, {"hunger": 60.0}, off)
    assert ask(view, ada, ("need",)) is None
    assert ask(view, ada, ("idle",), last=gather_wood()) is None


@pytest.mark.req("REQ-AGT-012")
def test_the_standing_job_is_off_by_default(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: with the default `routine.repeatable` (none), an idle villager's request goes to
    the LLM, while a pressing need is still answered by rule."""
    view, ada = setup(registry, make_world)
    assert ask(view, ada, ("idle",), last=gather_wood()) is None
    view, ada = setup(registry, make_world, {"hunger": 60.0}, carried=FOOD)
    got = ask(view, ada, ("need",))
    assert got is not None and got.rule == "need"
