"""The optional scripted opportunist (M3b; REQ-AGT-008 AC3)."""

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any

import pytest

from pericles.agents.config import AgentConfig, ScriptedConfig
from pericles.agents.controller import Controller
from pericles.agents.scripted import ChildMind, ScriptedMind, scripted_controller
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.intents import Intent, Intervene, Take
from pericles.core.inventory import Inventory
from pericles.core.life import SLEEP
from pericles.core.state import Activity, Villager, WorldState
from pericles.experiment.defaults import default_config, default_settings_mapping
from pericles.experiment.settings import agent_config_from_mapping

MakeWorld = Callable[..., WorldState]
ROWS = ["." * 24] * 8
ON = AgentConfig(scripted=ScriptedConfig(opportunist=True))
STORE = "b1"
HUNGRY = {"hunger": 80.0}


def world(
    registry: Registry,
    make_world: MakeWorld,
    *others: Villager,
    hunger: float = 80.0,
    berries: int = 10,
    ownership: Ownership | None = None,
) -> tuple[WorldState, Villager]:
    """Greta (2,1), hungry, no food; a store of a far-off owner, with berries, at (8,1)."""
    greta = Villager("g", "Greta", Coord(2, 1), needs={"hunger": hunger})
    owner = Villager("o", "Olga", Coord(22, 7))
    state = make_world(ROWS, [greta, owner, *others])
    store = Building(
        STORE,
        "storehouse",
        Coord(8, 1),
        ownership or Ownership("personal", ("o",)),
        complete=True,
        storage=Inventory(),
    )
    store.storage.add(registry, "berries", berries)
    state.buildings[STORE] = store
    state.next_building = 2
    return state, greta


def play(
    registry: Registry,
    state: WorldState,
    config: AgentConfig,
    ticks: int,
    controller: Controller | None = None,
    extra: Callable[[int], Sequence[Intent]] = lambda tick: (),
) -> tuple[Controller, list[Event], list[tuple[str, dict[str, Any]]]]:
    ctx = Context.build(registry, default_config())
    engine = Engine(registry, ctx.config)
    ctl = controller or scripted_controller(ctx, config)
    events: list[Event] = []
    notes: list[tuple[str, dict[str, Any]]] = []
    for _ in range(ticks):
        intents = [*ctl.intents(state), *extra(state.tick)]
        stepped = list(engine.step(state, intents)[1])
        ctl.observe(state, stepped)
        events += stepped
        notes += ctl.events()
    return ctl, events, notes


def takes(events: Sequence[Event], store: str = STORE) -> list[Event]:
    return [e for e in events if e.kind == "take_started" and e.data["store"] == store]


@pytest.mark.req("REQ-AGT-008")
def test_opportunist_takes_when_hungry_and_unseen(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: hungry, no food at hand, no usable store with food, nobody awake near the private
    store: it walks there and starts a slow take of `opportunist_take_qty`, labelled
    `template: "opportunist"` in its `plan_made`."""
    state, _ = world(registry, make_world)
    config = AgentConfig(scripted=ScriptedConfig(opportunist=True, opportunist_take_qty=3))
    _, events, notes = play(registry, state, config, 40)
    started = takes(events)
    assert len(started) == 1
    assert started[0].data["actor"] == "g"
    assert started[0].data["item"] == "berries" and started[0].data["qty"] == 3
    made = [d for kind, d in notes if kind == "plan_made"]
    assert len(made) == 1  # one plan for the whole walk, not one a tick
    assert made[0]["actor"] == "g"
    assert made[0]["template"] == "opportunist" and made[0]["model"] is None


@pytest.mark.req("REQ-AGT-008")
def test_opportunist_waits_when_watched(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: an awake adult it can see within `witness_radius` of the store stops the take; a
    sleeper, a child and an adult beyond the radius do not."""
    watcher = Villager("w", "Wim", Coord(8, 4))  # 3 from the store, in view of Greta
    state, _ = world(registry, make_world, watcher)
    _, events, notes = play(registry, state, ON, 40)
    assert takes(events) == []
    assert not [d for kind, d in notes if kind == "plan_made"]

    asleep = Villager(
        "w",
        "Wim",
        Coord(8, 4),
        needs={"fatigue": 100.0},
        activity=Activity(SLEEP, "sleep", None, 1e6, 0.0, 1.0),
    )
    child = Villager("k", "Kit", Coord(9, 4), adult=False)
    far = Villager("f", "Fay", Coord(8, 8))  # 7 from the store: out of the radius of 6
    state, _ = world(registry, make_world, asleep, child, far)
    assert child.adult is False and far.pos.manhattan(Coord(8, 1)) > ON.witness_radius
    _, events, _ = play(registry, state, ON, 40)
    assert takes(events)


@pytest.mark.req("REQ-AGT-008")
def test_opportunist_leaves_when_interrupted(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: after `intervened` it does not retry that store the same day, but does the next."""
    helper = Villager("c", "Cy", Coord(20, 6))  # out of the store's radius until it steps in
    state, greta = world(registry, make_world, helper)
    ctx = Context.build(registry, default_config())
    ctl = scripted_controller(ctx, ON)
    engine = Engine(registry, ctx.config)
    events: list[Event] = []
    for _ in range(60):
        if takes(events):
            break
        stepped = list(engine.step(state, ctl.intents(state))[1])
        ctl.observe(state, stepped)
        events += stepped
    assert len(takes(events)) == 1
    helper_at = state.villagers["c"]
    helper_at.pos = Coord(greta.pos.x, greta.pos.y + 1)
    stepped = list(engine.step(state, [Intervene("c", "g")])[1])
    ctl.observe(state, stepped)
    assert [e.kind for e in stepped if e.kind == "intervened"] == ["intervened"]
    helper_at.pos = Coord(20, 6)  # gone again: only the memory of the day keeps Greta away
    _, later, _ = play(registry, state, ON, 60, ctl)
    assert takes(later) == []
    state.tick = ctx.config.calendar.ticks_per_day  # the next day; hunger is as high as ever
    state.villagers["g"].needs["hunger"] = 80.0
    _, morrow, _ = play(registry, state, ON, 60, ctl)
    assert takes(morrow)  # (after a meal it may still be hungry, and take again)


@pytest.mark.req("REQ-AGT-008")
def test_opportunist_off_by_default(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: with the default config nobody takes from a store they may not use."""
    assert AgentConfig().scripted.opportunist is False
    state, _ = world(registry, make_world)
    _, events, notes = play(registry, state, AgentConfig(), 40)
    assert takes(events) == []
    assert not [d for kind, d in notes if kind == "plan_made"]


@pytest.mark.req("REQ-AGT-008")
def test_llm_fallback_never_steals(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: the scripted mind that drives a model villager's fallback, and a hungry child, do
    not run the rule, though the flag is on."""
    state, greta = world(registry, make_world)
    ctx = Context.build(registry, default_config())
    ctl = scripted_controller(ctx, ON)
    view = ctl.view(state)
    assert isinstance(ScriptedMind().decide(view, greta).intent, Take) is False
    greta.model = "m1"
    decision = ScriptedMind().decide(view, greta)
    assert decision is not None and decision.target != STORE
    child = replace(greta, id="k", adult=False, model=None)
    decision = ChildMind().decide(view, child)
    assert decision is not None and decision.target != STORE
    # the same villager without a model does go for it
    greta.model = None
    decision = ScriptedMind().decide(view, greta)
    assert decision is not None and decision.target == STORE


@pytest.mark.req("REQ-AGT-008")
@pytest.mark.parametrize("case", ["fed", "food_in_hand", "usable_store", "no_food_there"])
def test_opportunist_needs_all_its_conditions(
    registry: Registry, make_world: MakeWorld, case: str
) -> None:
    """AC3: not hungry, food at hand, a usable store holding food, or a private store with no
    food: each alone means no take."""
    state, greta = world(
        registry,
        make_world,
        hunger=10.0 if case == "fed" else 80.0,
        berries=0 if case == "no_food_there" else 10,
    )
    if case == "food_in_hand":
        greta.inventory.add(registry, "berries", 6)
    if case == "usable_store":
        commons = Building(
            "b2",
            "storehouse",
            Coord(3, 6),
            Ownership("communal"),
            complete=True,
            storage=Inventory(),
        )
        commons.storage.add(registry, "berries", 10)
        state.buildings["b2"] = commons
    _, events, _ = play(registry, state, ON, 40)
    assert takes(events) == []


@pytest.mark.req("REQ-AGT-008")
def test_opportunist_picks_nearest_private_store(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: of two private stores with food it goes to the nearer; a store out of sight, or a
    communal one, is not a candidate."""
    state, _ = world(registry, make_world)
    near = Building(
        "b0",
        "storehouse",
        Coord(5, 1),
        Ownership("personal", ("o",)),
        complete=True,
        storage=Inventory(),
    )
    near.storage.add(registry, "berries", 4)
    state.buildings["b0"] = near
    _, events, _ = play(registry, state, ON, 40)
    assert takes(events, "b0") and not takes(events)


@pytest.mark.req("REQ-AGT-008")
def test_opportunist_settings_are_validated_and_loaded() -> None:
    """AC3: `opportunist_take_qty` must be positive, and both settings load from a settings
    mapping under `agents.scripted`."""
    with pytest.raises(ValueError, match="opportunist_take_qty"):
        AgentConfig(scripted=ScriptedConfig(opportunist_take_qty=0))
    loaded = agent_config_from_mapping(
        {"scripted": {"opportunist": True, "opportunist_take_qty": 5}}
    )
    assert loaded.scripted == ScriptedConfig(opportunist=True, opportunist_take_qty=5)


@pytest.mark.req("REQ-AGT-008")
def test_stop_is_remembered_across_a_snapshot(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: the store a villager was stopped at is kept in its (serialised) memory until the
    day ends, so a restored run still keeps away from it."""
    state, _ = world(registry, make_world)
    ctx = Context.build(registry, default_config())
    ctl = scripted_controller(ctx, ON)
    ctl.intents(state)
    per_day = ctx.config.calendar.ticks_per_day
    stopped = Event(
        5,
        0,
        "intervened",
        {"actor": "c", "target": "g", "work": "take", "ident": "berries", "store": STORE},
    )
    ctl.observe(state, [stopped])
    assert ctl.memory["g"].avoid == {STORE: per_day}
    again = scripted_controller(ctx, ON)
    again.load(ctl.to_dict())
    assert again.memory["g"].avoid == {STORE: per_day}
    off = scripted_controller(ctx, AgentConfig())
    off.intents(state)
    off.observe(state, [stopped])
    assert off.memory["g"].avoid == {}


@pytest.mark.req("REQ-AGT-008")
def test_opportunist_take_qty_defaults_to_three() -> None:
    """AC3: the packaged default of `opportunist_take_qty` is 3 (plan Global Constraints)."""
    assert ScriptedConfig().opportunist_take_qty == 3
    assert (
        agent_config_from_mapping(default_settings_mapping()["agents"]).scripted == ScriptedConfig()
    )


def _goes_for_store(registry: Registry, state: WorldState) -> bool:
    ctx = Context.build(registry, default_config())
    view = scripted_controller(ctx, ON).view(state)
    decision = ScriptedMind().decide(view, state.villagers["g"])
    return decision is not None and decision.template == "opportunist"


@pytest.mark.req("REQ-AGT-008")
def test_opportunist_ignores_a_seen_adult_out_of_the_stores_witness_range(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: an awake adult Greta can see (7 away) but who is 13 from the store, beyond its
    witness range, does not stop the take; the same adult 3 from the store does."""
    store = Coord(8, 1)
    far = Villager("w", "Wim", Coord(2, 8))
    state, greta = world(registry, make_world, far)
    assert greta.pos.manhattan(far.pos) <= ON.perception_radius
    assert far.pos.manhattan(store) > ON.witness_radius
    assert _goes_for_store(registry, state)
    far.pos = Coord(8, 4)
    assert not _goes_for_store(registry, state)


@pytest.mark.req("REQ-AGT-008")
def test_opportunist_does_not_count_an_adult_it_cannot_see(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: it only counts what it perceives: an adult within the store's witness range but
    beyond Greta's `perception_radius` is not counted (the controller's perception ruling)."""
    state, greta = world(registry, make_world, Villager("w", "Wim", Coord(14, 1)))
    greta.pos = Coord(0, 1)
    unseen = state.villagers["w"]
    assert unseen.pos.manhattan(Coord(8, 1)) <= ON.witness_radius
    assert greta.pos.manhattan(unseen.pos) > ON.perception_radius
    assert _goes_for_store(registry, state)
    unseen.pos = Coord(10, 1)  # now within her view
    assert not _goes_for_store(registry, state)
