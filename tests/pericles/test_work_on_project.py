"""Working on the village project: bring materials to a communal site and build (M3f Task 5;
REQ-AGT-013 AC5, REQ-SOC-009, REQ-AGT-014, REQ-AGT-002, REQ-AGT-010)."""

import itertools
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from test_meeting_soon import llm_world, mind_of, plan_calls

from pericles.agents import prompt
from pericles.agents.config import HOURS_PER_DAY, STEERING, AgentConfig, ticks_for_hours
from pericles.agents.executor import Progress, advance, begin
from pericles.agents.expand import Unexpandable, expand, project_sites
from pericles.agents.intents import ACTIONS_OF, SELF_INTENTS, TEXT, Intent, menu_for
from pericles.agents.plan import Plan, Step, catalog_for, check_plan
from pericles.agents.planmind import Record
from pericles.agents.scorer import score
from pericles.agents.view import Memory, NodeIndex, View
from pericles.analysis import intent_vocab
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import Construct, MoveTo
from pericles.core.inventory import Inventory
from pericles.core.laws import Law, enact
from pericles.core.nodes import Node
from pericles.core.state import Activity, Villager, WorldState

MakeWorld = Callable[..., WorldState]
ROWS = ("." * 16,) * 12
CONFIG = AgentConfig()
SITE = "m1"
MILL_NEEDS = "12 wood, 6 stone"


def make(
    registry: Registry,
    make_world: MakeWorld,
    *,
    stock: dict[str, int] | None = None,
    carrying: dict[str, int] | None = None,
    delivered: dict[str, int] | None = None,
    ownership: Ownership | None = None,
) -> tuple[WorldState, Engine]:
    """Ana at (3,3), a communal storehouse s0 at (6,3) holding `stock`, and an unfinished mill
    m1 at (3,6) with `delivered` so far (communal unless `ownership` says otherwise)."""
    ana = Villager("a", "Ana", Coord(3, 3), inventory=Inventory(dict(carrying or {})))
    state = make_world(ROWS, [ana])
    state.buildings["s0"] = Building(
        "s0",
        "storehouse",
        Coord(6, 3),
        Ownership("communal"),
        complete=True,
        storage=Inventory(dict({"wood": 4} if stock is None else stock)),
    )
    state.buildings[SITE] = Building(
        SITE,
        "mill",
        Coord(3, 6),
        Ownership("communal") if ownership is None else ownership,
        delivered=dict(delivered or {}),
    )
    state.next_building = 2
    return state, Engine(registry)


def view_for(
    engine: Engine, state: WorldState, memory: dict[str, Memory] | None = None
) -> tuple[View, Villager]:
    view = View(
        engine.context,
        state,
        CONFIG,
        NodeIndex(state.nodes.values(), CONFIG.index_cell),
        {} if memory is None else memory,
    )
    return view, state.villagers["a"]


def project(site: str = SITE) -> Intent:
    return Intent(kind="work_on_project", fields={"site": site}, reason="For the village.")


def plan_of(engine: Engine, state: WorldState, site: str = SITE) -> Plan | Unexpandable:
    view, ana = view_for(engine, state)
    return expand(view, ana, project(site), catalog_for(view, ana), CONFIG)


def drive(
    engine: Engine, state: WorldState, plan: Plan, ticks: int = 400
) -> tuple[list[Event], list[str], int]:
    """Run `plan` as the controller would: each tick the executor decides for a villager with
    nothing on, and its intent goes to the engine. Returns the events, the failures and how
    many steps finished."""
    events: list[Event] = []
    failed: list[str] = []
    index = 0
    progress = begin(state.tick, state.villagers["a"], plan.steps[0])
    for _ in range(ticks):
        view, ana = view_for(engine, state)
        intents = []
        busy = bool(ana.path) or ana.activity is not None
        while index < len(plan.steps):
            out = advance(view, ana, plan.steps[index], progress)
            if out.done:
                index += 1
                if index < len(plan.steps):
                    progress = begin(state.tick, ana, plan.steps[index])
                continue
            if out.failed is not None:
                failed.append(out.failed)
                index = len(plan.steps)
            elif out.decision is not None and not busy:
                intents.append(out.decision.intent)
            break
        events += engine.step(state, intents)[1]
        if index >= len(plan.steps):
            break
    return events, failed, index


@pytest.mark.req("REQ-AGT-013")
def test_work_on_project_takes_from_the_storehouse_delivers_and_builds(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC5: a mill site needs wood 12, stone 6; the storehouse holds 4 wood. The plan takes the
    4 wood, then builds with hours; run through the executor the 4 wood are delivered and the
    step ends done, without a failure, though materials still remain."""
    state, engine = make(registry, make_world)
    plan = plan_of(engine, state)
    assert isinstance(plan, Plan)
    assert plan.goal == "work_on_project"
    assert plan.steps == (
        Step(action="take", target="wood", qty=4),
        Step(action="build", target="mill", hours=CONFIG.project_work_hours),
    )
    view, ana = view_for(engine, state)
    assert (
        check_plan(
            plan, catalog_for(view, ana), CONFIG.max_plan_steps, max_build_hours=HOURS_PER_DAY
        )
        is None
    )
    events, failed, finished = drive(engine, state, plan)
    assert failed == []
    assert finished == len(plan.steps)
    delivered = [e.data for e in events if e.kind == "delivered"]
    assert [(d["item"], d["qty"]) for d in delivered] == [("wood", 4)]
    assert state.buildings[SITE].delivered == {"wood": 4}
    assert state.buildings["s0"].storage.count("wood") == 0
    assert not [e for e in events if e.kind in ("intent_rejected", "law_violation")]


@pytest.mark.req("REQ-AGT-013")
def test_work_on_project_builds_for_the_configured_hours_when_nothing_is_missing(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC5: with every material delivered, the villager works at the site for
    `project_work_hours` and the step is then done, while the work goes on if the site is not."""
    state, engine = make(registry, make_world, stock={}, delivered={"wood": 12, "stone": 6})
    plan = plan_of(engine, state)
    assert plan == Plan(
        goal="work_on_project",
        steps=(Step(action="build", target="mill", hours=CONFIG.project_work_hours),),
        reason="For the village.",
    )
    step = plan.steps[0]
    ana = state.villagers["a"]
    ana.pos = Coord(3, 5)  # beside the site
    progress = begin(state.tick, ana, step)
    view, _ = view_for(engine, state)
    out = advance(view, ana, step, progress)
    assert out.decision is not None and isinstance(out.decision.intent, Construct)
    assert progress.issued
    events = engine.step(state, [out.decision.intent])[1]
    assert any(e.kind == "work_started" for e in events)
    hours = ticks_for_hours(engine.context.config.calendar.tick_minutes, CONFIG.project_work_hours)
    assert hours > 1
    assert progress.base == 0  # the work began at tick 0
    state.tick = hours - 1  # not yet
    assert advance(view_for(engine, state)[0], ana, step, progress).done is False
    state.tick = hours
    assert advance(view_for(engine, state)[0], ana, step, progress).done is True


@pytest.mark.req("REQ-AGT-013")
def test_the_hours_run_from_the_start_of_the_work_not_the_step(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC5: walking to the site does not use up the hours; an interrupted construction that
    has time left is started again."""
    state, engine = make(registry, make_world, stock={}, delivered={"wood": 12, "stone": 6})
    step = Step(action="build", target="mill", hours=1.0)
    ana = state.villagers["a"]
    progress = begin(state.tick, ana, step)
    first = advance(view_for(engine, state)[0], ana, step, progress)
    assert first.decision is not None and isinstance(first.decision.intent, MoveTo)
    assert not progress.issued
    state.tick += 500  # a long walk
    ana.pos = Coord(3, 5)
    out = advance(view_for(engine, state)[0], ana, step, progress)
    assert out.decision is not None and isinstance(out.decision.intent, Construct)
    state.tick += 30
    again = advance(view_for(engine, state)[0], ana, step, progress)
    assert again.decision is not None and isinstance(again.decision.intent, Construct)
    assert not again.done


@pytest.mark.req("REQ-AGT-013")
def test_build_without_hours_still_fails_when_materials_are_missing(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC5: a build step with no hours (plan mode) fails listing what the site still needs, as
    it always has; with hours the same site ends the step done."""
    state, engine = make(
        registry, make_world, stock={}, carrying={"wood": 4}, delivered={"wood": 4}
    )
    ana = state.villagers["a"]
    ana.pos = Coord(3, 5)
    plain = Step(action="build", target="mill")
    progress = begin(state.tick, ana, plain)
    view, _ = view_for(engine, state)
    out = advance(view, ana, plain, progress)
    assert out.decision is not None  # it delivers what it carries first
    ana.inventory.items.clear()
    out = advance(view_for(engine, state)[0], ana, plain, progress)
    assert out.failed == "the mill still needs 6 stone, 8 wood"
    timed = Step(action="build", target="mill", hours=2.0)
    done = advance(view_for(engine, state)[0], ana, timed, begin(state.tick, ana, timed))
    assert done.done and done.failed is None


@pytest.mark.req("REQ-AGT-013")
def test_work_on_project_is_offered_only_with_an_unfinished_communal_site_and_something_to_bring(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC5: the menu lists work_on_project with the sites it can expand for, and only when a
    communal site is unfinished, not avoided, and something it needs can be brought."""

    def offered(state: WorldState, engine: Engine, memory: dict[str, Memory] | None = None) -> Any:
        view, ana = view_for(engine, state, memory)
        menu = menu_for(view, ana, catalog_for(view, ana), carry_on=False, config=CONFIG)
        option = menu.option("work_on_project")
        return None if option is None else [f.values for f in option.fields]

    state, engine = make(registry, make_world)
    assert offered(state, engine) == [(SITE,)]
    # carrying what the site needs is enough
    state, engine = make(registry, make_world, stock={}, carrying={"stone": 2})
    assert offered(state, engine) == [(SITE,)]
    # nothing in hand, in a store or to gather
    state, engine = make(registry, make_world, stock={})
    assert offered(state, engine) is None
    # a site of someone's own is not the village's
    state, engine = make(registry, make_world, ownership=Ownership("personal", ("b",)))
    assert offered(state, engine) is None
    # a finished site is no project
    state, engine = make(registry, make_world)
    state.buildings[SITE].complete = True
    assert offered(state, engine) is None
    # a site the villager avoids is left out
    state, engine = make(registry, make_world)
    memory = {"a": Memory(avoid={SITE: state.tick + 100})}
    assert offered(state, engine, memory) is None
    # no site at all
    state, engine = make(registry, make_world)
    del state.buildings[SITE]
    assert offered(state, engine) is None


@pytest.mark.req("REQ-AGT-013")
def test_work_on_project_of_a_complete_or_unknown_site_cannot_be_expanded(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC5: the planner says why a site cannot be worked on."""
    state, engine = make(registry, make_world)
    state.buildings[SITE].complete = True
    found = plan_of(engine, state)
    assert isinstance(found, Unexpandable) and SITE in found.reason
    found = plan_of(engine, state, "nowhere")
    assert isinstance(found, Unexpandable) and "nowhere" in found.reason
    state, engine = make(registry, make_world, stock={})
    found = plan_of(engine, state)
    assert isinstance(found, Unexpandable) and found.reason


@pytest.mark.req("REQ-SOC-009")
def test_takes_for_the_project_are_judged_by_laws(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: the take the project's plan makes is an ordinary take: a law forbidding takes from
    the storehouse makes it a law_violation."""
    state, engine = make(registry, make_world)
    law = Law.from_dict(
        {
            "id": "",
            "version": 1,
            "text": "Nobody takes from the storehouse.",
            "author": "villagers",
            "enacted_tick": 0,
            "mode": "by_villagers",
            "penalty": None,
            "rule": {"hook": "forbid", "action": "take", "scope": None},
        }
    )
    assert enact(engine.context, state, law, "villagers", None, EventSink(0)) is None
    plan = plan_of(engine, state)
    assert isinstance(plan, Plan)
    events, _, _ = drive(engine, state, plan)
    violations = [e.data for e in events if e.kind == "law_violation"]
    assert [(v["actor"], v["act"], v["store"], v["item"]) for v in violations] == [
        ("a", "take", "s0", "wood")
    ]


@pytest.mark.req("REQ-AGT-014")
def test_scorer_never_chooses_work_on_project(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: work_on_project is a civic act, not a self-directed one: it is not a SELF intent and
    the scorer, with a site and a stock to build it from, never returns it."""
    assert "work_on_project" not in SELF_INTENTS
    seen = set()
    for seed, hunger in itertools.product(range(5), (0.0, 40.0, 90.0)):
        state, engine = make(registry, make_world)
        state.villagers["a"].needs["hunger"] = hunger
        state.villagers["a"].home = None
        state.seed = seed
        view, ana = view_for(engine, state)
        chosen = score(view, ana, catalog_for(view, ana), CONFIG)
        if chosen is not None:
            seen.add(chosen.kind)
    assert "work_on_project" not in seen


@pytest.mark.req("REQ-AGT-002")
def test_prompt_shows_known_communal_sites_and_their_needs(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: beside the village goals, the villager sees each unfinished communal site and what
    it still needs, in plain facts; finished sites and a villager's own sites are not shown."""
    state, engine = make(registry, make_world, delivered={"wood": 5})
    state.buildings["h9"] = Building(
        "h9", "house", Coord(9, 9), Ownership("personal", ("a",)), delivered={}
    )
    state.buildings["f1"] = Building(
        "f1", "farm", Coord(9, 1), Ownership("communal"), complete=True
    )
    view, _ = view_for(engine, state)
    lines = prompt.village_sites(view)
    assert lines == (f"- mill {SITE}: site needing 6 stone, 7 wood",)
    for line in lines:
        for phrase in STEERING:
            assert phrase not in line.lower()
    state.buildings[SITE].complete = True
    assert prompt.village_sites(view_for(engine, state)[0]) == ()


@pytest.mark.req("REQ-AGT-013")
def test_work_on_project_is_in_the_vocabulary() -> None:
    """AC5: the kind has its menu line and a plain-words entry for the chronicle."""
    assert TEXT["work_on_project"] == "bring materials to a village building site and work on it"
    assert ACTIONS_OF["work_on_project"] == ("build",)
    assert "work_on_project" in intent_vocab.KIND_WORDS


@pytest.mark.req("REQ-AGT-013")
def test_project_work_hours_validated() -> None:
    """AC5: project_work_hours is a setting, positive, and 2.0 by default."""
    assert AgentConfig().project_work_hours == 2.0
    assert replace(AgentConfig(), project_work_hours=0.5).project_work_hours == 0.5
    for bad in (0.0, -1.0):
        with pytest.raises(ValueError, match="project_work_hours"):
            AgentConfig(project_work_hours=bad)


@pytest.mark.req("REQ-AGT-013")
def test_a_villager_working_on_the_project_is_made_due_when_the_hours_are_up(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC5: a construction runs until its site is done, so the villager is busy for longer than
    the project's hours; once they are up the step is due and the villager is asked again,
    though still working. Before that nothing is asked."""
    controller, _, state, backend = llm_world(registry, make_world)
    state.tick = 1000
    state.buildings[SITE] = Building(
        SITE, "mill", Coord(3, 3), Ownership("communal"), delivered={"wood": 12, "stone": 6}
    )
    ana, mind = state.villagers["a"], mind_of(controller)
    ana.activity = Activity("construction", "mill", SITE, 300.0, 0.0, 1.0)
    timed = Plan(
        goal="work_on_project", steps=(Step(action="build", target="mill", hours=1.0),), reason="r"
    )
    mind.records = {
        "a": Record(
            plan=timed,
            planned_tick=state.tick,
            progress=Progress(issued=True, base=1000, site=SITE),
        )
    }
    ticks = ticks_for_hours(controller.ctx.config.calendar.tick_minutes, 1.0)
    state.tick = 1000 + ticks - 1
    assert not mind.step_due(controller.view(state), ana)
    controller.intents(state)
    assert plan_calls(backend, "a") == []
    state.tick += 1
    assert mind.step_due(controller.view(state), ana)
    controller.intents(state)
    assert len(plan_calls(backend, "a")) == 1
    record = mind.records["a"]
    assert not (record.plan is not None and record.plan.goal == "work_on_project")
    ana.activity = None
    assert not mind.step_due(controller.view(state), ana)  # nothing running, nothing due


@pytest.mark.req("REQ-AGT-013")
def test_hours_on_build_are_only_for_the_step_planner(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC5: a model-written plan (check_plan as plan mode calls it) cannot carry hours on a
    build; the step planner's plans can, if finite, positive and at most a day."""
    state, engine = make(registry, make_world)
    view, ana = view_for(engine, state)
    catalog = catalog_for(view, ana)

    def build(hours: float) -> Plan:
        step = Step.model_construct(action="build", target="mill", hours=hours)
        return Plan.model_construct(goal="g", steps=(step,), reason="r")

    plan = build(2.0)
    problem = check_plan(plan, catalog, CONFIG.max_plan_steps)
    assert problem == "steps[0].hours: only detain takes hours"
    day = float(HOURS_PER_DAY)
    assert check_plan(plan, catalog, CONFIG.max_plan_steps, max_build_hours=day) is None
    assert check_plan(build(day), catalog, 8, max_build_hours=day) is None
    for bad in (float("inf"), float("nan"), day + 0.5, 0.0, -1.0):
        found = check_plan(build(bad), catalog, 8, max_build_hours=day)
        assert found is not None and found.startswith("steps[0].hours"), bad


@pytest.mark.req("REQ-AGT-013")
def test_project_work_hours_is_finite_and_at_most_a_day() -> None:
    """AC5: the setting is bounded as the step planner's plans are."""
    for bad in (float("inf"), float("nan"), HOURS_PER_DAY + 1.0):
        with pytest.raises(ValueError, match="project_work_hours"):
            AgentConfig(project_work_hours=bad)
    assert AgentConfig(project_work_hours=float(HOURS_PER_DAY)).project_work_hours == HOURS_PER_DAY


def offered_sites(
    engine: Engine, state: WorldState, memory: dict[str, Memory] | None = None
) -> tuple[str, ...]:
    view, ana = view_for(engine, state, memory)
    return project_sites(view, ana)


@pytest.mark.req("REQ-AGT-013")
def test_only_the_site_the_build_would_join_is_offered(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC5: the executor joins the first site of a kind the villager does not avoid, so with two
    communal mills only that one is offered; a private site first of its kind is joined instead
    and offers nothing; avoiding the first leaves the second."""
    state, engine = make(registry, make_world)
    state.buildings["m2"] = Building("m2", "mill", Coord(8, 8), Ownership("communal"))
    assert offered_sites(engine, state) == (SITE,)
    memory = {"a": Memory(avoid={SITE: state.tick + 100})}
    assert offered_sites(engine, state, memory) == ("m2",)
    state.buildings["m0"] = Building("m0", "mill", Coord(10, 1), Ownership("personal", ("b",)))
    assert offered_sites(engine, state) == ()
    found = plan_of(engine, state, SITE)
    assert isinstance(found, Unexpandable) and SITE in found.reason


@pytest.mark.req("REQ-AGT-013")
def test_the_project_gathers_what_the_stores_lack(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC5: with an empty storehouse and a tree in reach the plan gathers wood, then builds; with
    a little wood in the storehouse it takes that first and gathers the rest."""
    state, engine = make(registry, make_world, stock={})
    state.nodes["t0"] = Node("t0", "tree", Coord(5, 3), 40)
    plan = plan_of(engine, state)
    assert isinstance(plan, Plan)
    assert [(s.action, s.target) for s in plan.steps] == [
        ("gather", "wood"),
        ("build", "mill"),
    ]
    assert plan.steps[0].qty is not None and plan.steps[0].qty > 0
    state, engine = make(registry, make_world, stock={"wood": 4})
    state.nodes["t0"] = Node("t0", "tree", Coord(5, 3), 40)
    plan = plan_of(engine, state)
    assert isinstance(plan, Plan)
    assert [(s.action, s.target) for s in plan.steps[:2]] == [("take", "wood"), ("gather", "wood")]
    assert plan.steps[0].qty == 4


@pytest.mark.req("REQ-AGT-013")
def test_a_full_load_with_nothing_the_site_needs_is_not_offered(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC5: a villager who can carry no more and holds nothing the site needs cannot bring
    anything, so the project is not offered; one with the site's needs in hand still is."""
    heavy = {"berries": 10_000}
    state, engine = make(registry, make_world, carrying=heavy)
    view, ana = view_for(engine, state)
    assert ana.inventory.weight(registry) >= engine.context.config.carry_limit
    found = plan_of(engine, state)
    assert isinstance(found, Unexpandable) and "brought" in found.reason
    menu = menu_for(view, ana, catalog_for(view, ana), carry_on=False, config=CONFIG)
    assert menu.option("work_on_project") is None
    state, engine = make(registry, make_world, carrying={**heavy, "wood": 1})
    assert isinstance(plan_of(engine, state), Plan)
