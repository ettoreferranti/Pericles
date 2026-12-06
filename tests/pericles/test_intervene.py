"""Intervention in another's work, and the triggers it fires (M3b; REQ-SOC-022)."""

import json
from collections.abc import Callable, Sequence

import pytest

from pericles.agents.config import DEFAULT_TRIGGERS, TRIGGERS, AgentConfig
from pericles.agents.controller import Controller
from pericles.agents.plan import ACTIONS, Catalog, Plan, Step, catalog_for, check_plan
from pericles.agents.planmind import PlanMind, Record, plan_minds
from pericles.agents.routine import routine
from pericles.agents.scripted import scripted_controller
from pericles.agents.social import Social
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.intents import Intent, Intervene, Take, Wait
from pericles.core.inventory import Inventory
from pericles.core.life import SLEEP, sleeping
from pericles.core.nodes import Node
from pericles.core.state import Activity, Villager, Watch, WorldState
from pericles.experiment.defaults import default_config
from pericles.llm.cache import ResponseCache
from pericles.llm.fake import FakeBackend, FakeRule
from pericles.llm.gateway import FailurePolicy, Gateway
from pericles.llm.types import ModelSpec, Sampling

MakeWorld = Callable[..., WorldState]
ROWS = ("........", "........", "..~.....")
CALENDAR = default_config().calendar
MINUTES = 10  # EngineConfig.take_unowned_minutes, with one-minute ticks


def setup(make_world: MakeWorld, econ: Registry) -> tuple[WorldState, Building]:
    """Ana (1,0) owns the hut (2,0) with 5 wood; Bo (4,0) takes; Cy (5,1) is within reach of Bo."""
    people = [
        Villager("a", "Ana", Coord(1, 0)),
        Villager("b", "Bo", Coord(4, 0)),
        Villager("c", "Cy", Coord(5, 1)),
    ]
    state = make_world(ROWS, people)
    hut = Building("b0", "hut", Coord(2, 0), Ownership("personal", ("a",)), complete=True)
    hut.storage.add(econ, "wood", 5)
    state.buildings["b0"] = hut
    state.next_building = 1
    return state, hut


def kinds(events: Sequence[Event]) -> list[str]:
    return [e.kind for e in events]


def run(engine: Engine, state: WorldState, intents: Sequence[Intent], ticks: int) -> list[Event]:
    events = list(engine.step(state, intents)[1])
    for _ in range(ticks - 1):
        events += engine.step(state, [])[1]
    return events


def rejections(events: Sequence[Event]) -> list[str]:
    return [str(e.data["reason"]) for e in events if e.kind == "intent_rejected"]


@pytest.mark.req("REQ-SOC-022")
def test_intervention_stops_the_take(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: an intervention interrupts the take half-way: nothing moves and no `take_unowned`
    follows, `intervened` is emitted, both parties remember it by name and a bystander too."""
    state, hut = setup(make_world, econ)
    engine = Engine(econ)
    engine.step(state, [Take("b", "b0", "wood", 2)])
    events = run(engine, state, [Intervene("c", "b")], 1)
    assert [e.kind for e in events if e.kind in ("work_interrupted", "intervened")] == [
        "work_interrupted",
        "intervened",
    ]
    stopped = next(e for e in events if e.kind == "work_interrupted")
    assert stopped.data["cause"] == "intervened" and stopped.data["actor"] == "b"
    told = next(e for e in events if e.kind == "intervened")
    assert dict(told.data) == {
        "actor": "c",
        "target": "b",
        "work": "take",
        "ident": "wood",
        "store": "b0",
    }
    later = run(engine, state, [], MINUTES + 2)
    assert not {"item_taken", "take_unowned"} & set(kinds(events + later))
    assert hut.storage.items == {"wood": 5}
    assert state.villagers["b"].inventory.items == {} and state.villagers["b"].activity is None
    social = Social()
    social.observe(state, events, AgentConfig(), calendar=CALENDAR)
    for vid, other in (("b", "Cy"), ("c", "Bo"), ("a", "Cy")):
        texts = [m.text for m in social.memories.of(vid)]
        assert any(other in t and "stopped" in t for t in texts), (vid, texts)


@pytest.mark.req("REQ-SOC-022")
def test_intervention_of_other_work_has_no_store(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: work that is not a take names no store: `store` is null."""
    state, _ = setup(make_world, econ)
    engine = Engine(econ)
    engine.step(state, [Take("b", "b0", "wood", 1)])
    state.villagers["b"].activity.kind = "recipe"  # type: ignore[union-attr]
    events = run(engine, state, [Intervene("c", "b")], 1)
    told = next(e for e in events if e.kind == "intervened")
    assert told.data["work"] == "recipe" and told.data["store"] is None


@pytest.mark.req("REQ-SOC-022")
def test_intervene_needs_reach_and_work(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: beyond `intervene_reach` is `out_of_reach`; a target with no work, asleep, or
    unknown is `nothing_to_stop` / `unknown_target`; the reach itself is allowed."""
    state, _ = setup(make_world, econ)
    engine = Engine(econ)
    assert EngineConfig().intervene_reach == 2
    engine.step(state, [Take("b", "b0", "wood", 1)])
    state.villagers["c"].pos = Coord(7, 0)  # three tiles from Bo
    far = run(engine, state, [Intervene("c", "b")], 1)
    assert rejections(far) == ["out_of_reach"] and state.villagers["b"].activity is not None
    state.villagers["c"].pos = Coord(6, 0)  # exactly the reach
    near = run(engine, state, [Intervene("c", "b")], 1)
    assert rejections(near) == [] and "intervened" in kinds(near)
    idle = run(engine, state, [Intervene("c", "b")], 1)
    assert rejections(idle) == ["nothing_to_stop"] and "intervened" not in kinds(idle)
    state.villagers["b"].activity = Activity(SLEEP, SLEEP, None, 0.0, 0.0, 0.0)
    assert sleeping(state.villagers["b"])
    asleep = run(engine, state, [Intervene("c", "b")], 1)
    assert rejections(asleep) == ["nothing_to_stop"] and "work_interrupted" not in kinds(asleep)
    nobody = run(engine, state, [Intervene("c", "zed")], 1)
    assert rejections(nobody) == ["unknown_target"]


@pytest.mark.req("REQ-SOC-022")
def test_target_may_retry(econ: Registry, make_world: MakeWorld) -> None:
    """AC2: no cooldown: the target may start the same take at once, and a second
    intervention works as well."""
    state, hut = setup(make_world, econ)
    engine = Engine(econ)
    for _ in range(2):
        again = run(engine, state, [Take("b", "b0", "wood", 2)], 1)
        assert "take_started" in kinds(again) and rejections(again) == []
        stop = run(engine, state, [Intervene("c", "b")], 1)
        assert "intervened" in kinds(stop) and state.villagers["b"].activity is None
    assert hut.storage.items == {"wood": 5}


def test_intervene_reach_is_validated() -> None:
    with pytest.raises(ValueError, match="intervene_reach must be at least 1"):
        EngineConfig(intervene_reach=0)


# ---- agents ------------------------------------------------------------------------------


@pytest.mark.req("REQ-SOC-022")
def test_intervene_is_a_plan_action_at_villagers_in_sight(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: `intervene` targets villagers in sight and the executor walks to the target, then
    sends the Intervene once."""
    from pericles.agents.executor import advance, begin

    assert "intervene" in ACTIONS
    people = [Villager("a", "Ana", Coord(0, 0)), Villager("b", "Bo", Coord(6, 0))]
    state = make_world(ROWS, people)
    config = AgentConfig()
    view = View(
        Context.build(registry, default_config()),
        state,
        config,
        NodeIndex(state.nodes.values(), config.index_cell),
        {},
    )
    catalog = catalog_for(view, state.villagers["a"])
    assert catalog.targets["intervene"] == ("b",)
    step = Step(action="intervene", target="b")
    plan = Plan(goal="g", steps=(step,), reason="r")
    assert check_plan(plan, catalog, 6) is None
    assert any(line.startswith("- intervene") for line in catalog.lines())
    progress = begin(0, state.villagers["a"], step)
    walk = advance(view, state.villagers["a"], step, progress)
    assert walk.decision is not None and walk.decision.intent.kind == "move_to"
    state.villagers["a"].pos = Coord(5, 0)
    stop = advance(view, state.villagers["a"], step, progress)
    assert stop.decision is not None and stop.decision.intent == Intervene("a", "b")
    assert advance(view, state.villagers["a"], step, progress).done


@pytest.mark.req("REQ-SOC-022")
def test_new_triggers_are_enabled_by_default() -> None:
    """AC1: `saw_take` and `interrupted` are triggers, on by default."""
    assert {"saw_take", "interrupted"} <= set(TRIGGERS) & set(DEFAULT_TRIGGERS)


@pytest.mark.req("REQ-SOC-022")
@pytest.mark.parametrize("trigger", ["saw_take", "interrupted"])
def test_the_routine_tier_never_answers_these_triggers(
    registry: Registry, make_world: MakeWorld, trigger: str
) -> None:
    """AC1: ADR-0021 §1: a hungry villager with food gets a routine plan on `need`, but not
    when `saw_take` or `interrupted` is among the triggers."""
    ada = Villager(
        "ada",
        "Ada",
        Coord(1, 1),
        needs={"hunger": AgentConfig().act_at["eat"] + 1},
        inventory=Inventory({"berries": 3}),
    )
    state = make_world(["." * 12] * 12, [ada])
    config = AgentConfig()
    view = View(
        Context.build(registry, default_config()),
        state,
        config,
        NodeIndex(state.nodes.values(), config.index_cell),
        {},
    )
    cat = Catalog({"eat": ("berries",)}, {}, ("berries",))
    assert routine(view, ada, ("need",), cat, None, None, 0) is not None
    assert routine(view, ada, ("need", trigger), cat, None, None, 0) is None


GUARD = json.dumps({"goal": "watch", "steps": [{"action": "guard", "target": "b0"}], "reason": "r"})
REST = json.dumps({"goal": "rest", "steps": [{"action": "rest", "qty": 1}], "reason": "r"})


def llm_world(
    registry: Registry, make_world: MakeWorld, people: Sequence[Villager], replies: list[str]
) -> tuple[Controller, Engine, WorldState, FakeBackend]:
    agents = AgentConfig()
    backend = FakeBackend([FakeRule(tuple(replies), kind="plan")])
    gateway = Gateway(
        {"m": ModelSpec("f", "fake-model", Sampling(0.7, 0.9, 256))},
        {"f": backend},
        ResponseCache(None, "off"),
        FailurePolicy("wait", 0.0, 2.0, 0.0, 2),
        sleep=lambda s: None,
    )
    engine = Engine(registry, default_config())
    controller = scripted_controller(
        engine.context, agents, plan_minds(["m"], gateway.complete_all, agents, 7, Social(), None)
    )
    state = make_world(["." * 24] * 12, people, nodes=[Node("n0", "berry_bush", Coord(4, 2), 50)])
    state.buildings["b0"] = Building(
        "b0", "house", Coord(4, 4), Ownership("communal"), complete=True
    )
    hut = Building("s0", "storehouse", Coord(14, 4), Ownership("personal", ("x",)), complete=True)
    state.buildings["s0"] = hut
    return controller, engine, state, backend


def step_once(
    controller: Controller, engine: Engine, state: WorldState
) -> tuple[list[Event], list[tuple[str, dict]]]:  # type: ignore[type-arg]
    state, events = engine.step(state, controller.intents(state))
    controller.observe(state, events)
    return list(events), controller.events()


def mind_of(controller: Controller) -> PlanMind:
    mind = controller.minds["m"]
    assert isinstance(mind, PlanMind)
    return mind


def take_started(actor: str, tick: int) -> Event:
    data = {"actor": actor, "store": "s0", "item": "wood", "qty": 1, "owners": ["x"]}
    return Event(tick, 0, "take_started", data)


@pytest.mark.req("REQ-SOC-022")
def test_guard_replans_on_seen_take(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a guarding LLM villager gets a plan request with trigger `saw_take` when a take
    starts within `watch_radius`; the exclusions are pinned in
    `test_saw_take_rule`; and the routine tier does not answer it even when a need is due."""
    people = [Villager("g", "Gus", Coord(4, 5), model="m"), Villager("t", "Tom", Coord(15, 4))]
    controller, engine, state, backend = llm_world(
        registry, make_world, people, [GUARD, REST, REST]
    )
    guard, mind = state.villagers["g"], mind_of(controller)
    for _ in range(12):
        step_once(controller, engine, state)
        if guard.watch is not None:
            break
    assert guard.watch is not None and mind.records["g"].pending == []
    calls = len(backend.calls)
    mind.observe(state, [take_started("t", state.tick)])
    assert mind.records["g"].pending == ["saw_take"]
    controller.memory["g"].idle_until = 0
    guard.needs["hunger"] = AgentConfig().act_at["eat"] + 1  # a routine need is due as well
    guard.inventory = Inventory({"berries": 2})
    _, notes = step_once(controller, engine, state)
    assert len(backend.calls) == calls + 1  # the LLM, not the routine tier, answered
    made = dict(notes)["plan_made"]
    assert "saw_take" in made["triggers"] and "plan_routine" not in dict(notes)


@pytest.mark.req("REQ-SOC-022")
def test_seeing_a_take_wakes_the_guard_at_once(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: the guard is asked on the next tick, not after its idle pause."""
    people = [Villager("g", "Gus", Coord(4, 5), model="m"), Villager("t", "Tom", Coord(15, 4))]
    controller, engine, state, backend = llm_world(registry, make_world, people, [GUARD, REST])
    guard = state.villagers["g"]
    for _ in range(12):
        step_once(controller, engine, state)
        if guard.watch is not None:
            break
    step_once(controller, engine, state)  # asked, nothing to do: parked for idle_ticks
    assert controller.memory["g"].idle_until > state.tick + 1
    controller.observe(state, [take_started("t", state.tick)])
    assert controller.memory["g"].idle_until <= state.tick
    assert len(backend.calls) == 1
    step_once(controller, engine, state)
    assert len(backend.calls) == 2


@pytest.mark.req("REQ-SOC-022")
def test_target_replans_when_interrupted(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: the villager who was stopped asks again, with trigger `interrupted`; stopping
    their own work (cause actor) does not."""
    take = json.dumps(
        {
            "goal": "wood",
            "steps": [{"action": "take", "target": "s0", "item": "wood", "qty": 1}],
            "reason": "r",
        }
    )
    people = [Villager("t", "Tom", Coord(13, 4), model="m"), Villager("c", "Cy", Coord(14, 5))]
    controller, engine, state, backend = llm_world(registry, make_world, people, [take, REST])
    state.buildings["s0"].storage.add(registry, "wood", 3)
    for _ in range(6):
        step_once(controller, engine, state)
        if state.villagers["t"].activity is not None:
            break
    assert state.villagers["t"].activity is not None and len(backend.calls) == 1
    events = list(engine.step(state, [Intervene("c", "t")])[1])
    controller.observe(state, events)
    assert mind_of(controller).records["t"].pending == ["interrupted"]
    controller.memory["t"].idle_until = 0
    _, notes = step_once(controller, engine, state)
    assert dict(notes)["plan_made"]["triggers"] == ["interrupted"]
    assert len(backend.calls) == 2
    assert state.buildings["s0"].storage.items == {"wood": 3}


@pytest.mark.req("REQ-SOC-022")
def test_stopping_ones_own_work_does_not_fire_interrupted(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: a villager who ends their own take (cause actor) is not `interrupted`."""
    people = [Villager("t", "Tom", Coord(13, 4), model="m")]
    controller, engine, state, _ = llm_world(registry, make_world, people, [REST])
    state.buildings["s0"].storage.add(registry, "wood", 3)
    mind = mind_of(controller)
    mind.records["t"] = Record()
    engine.step(state, [Take("t", "s0", "wood", 1)])
    assert state.villagers["t"].activity is not None
    events = list(engine.step(state, [Wait("t")])[1])
    assert [e.data["cause"] for e in events if e.kind == "work_interrupted"] == ["actor"]
    mind.observe(state, events)
    assert mind.records["t"].pending == []


@pytest.mark.req("REQ-SOC-022")
def test_saw_take_rule(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: `saw_take` fires for an awake guard or patroller other than the taker within
    `watch_radius` of an engine-emitted `take_started`, and for nobody else. Every villager
    here is an LLM villager, so only the firing rule excludes them."""
    radius = AgentConfig().watch_radius
    assert radius == 12
    taker = Coord(13, 4)  # beside the store at (14, 4)
    guarding, patrolling = Watch("guard", "b0", 999), Watch("patrol", "b0", 999)
    # (id, position, watch, asleep)
    cases = [
        ("edge", Coord(1, 4), guarding, False),  # exactly watch_radius
        ("patrol", Coord(13, 6), patrolling, False),
        ("beyond", Coord(0, 4), guarding, False),  # one tile past it
        ("asleep", Coord(13, 7), guarding, True),
        ("follow", Coord(12, 4), Watch("follow", "t", 999), False),
        ("keeper", Coord(12, 5), Watch("keep_watch", None, 999), False),
        ("plain", Coord(12, 6), None, False),
    ]
    people = [Villager("t", "Tom", taker, model="m", watch=guarding)]  # a guarding taker
    people += [Villager(vid, vid, at, model="m", watch=w) for vid, at, w, _ in cases]
    controller, engine, state, _ = llm_world(registry, make_world, people, [REST])
    state.buildings["s0"].storage.add(registry, "wood", 3)
    mind = mind_of(controller)
    mind.records = {vid: Record() for vid in state.villagers}
    events = list(engine.step(state, [Take("t", "s0", "wood", 1)])[1])
    assert "take_started" in kinds(events)
    state.villagers["t"].watch = guarding  # the Take ended it; the taker still guards here
    state.villagers["asleep"].activity = Activity(SLEEP, SLEEP, None, 0.0, 0.0, 0.0)
    mind.observe(state, events)
    fired = sorted(vid for vid, r in mind.records.items() if "saw_take" in r.pending)
    assert fired == ["edge", "patrol"]
    assert mind.take_woken() == {"edge", "patrol"}
