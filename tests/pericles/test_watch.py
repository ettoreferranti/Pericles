"""Guard, patrol, follow and keep_watch (M3b; REQ-SOC-021 AC1-AC3)."""

import math
from collections.abc import Callable, Sequence

import pytest

from pericles.agents import prompt
from pericles.agents.config import PLAN_ACTIONS, STEERING, AgentConfig
from pericles.agents.controller import Controller
from pericles.agents.executor import Outcome, Progress, advance, begin
from pericles.agents.memories import MemoryItem
from pericles.agents.plan import ACTIONS, Plan, Step, catalog_for, check_plan
from pericles.agents.social import Social
from pericles.agents.view import Decision, Memory, NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.calendar import Calendar, Season
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import WATCH_MODES, Intent, MoveTo, Sleep, StartWatch, Take, Wait
from pericles.core.life import SLEEP
from pericles.core.state import Activity, Villager, Watch, WorldState
from pericles.experiment.defaults import default_config

MakeWorld = Callable[..., WorldState]
ROWS = ["." * 24] * 8
CALENDAR = default_config().calendar
HOUSE_AT = Coord(10, 4)


def person(vid: str, name: str, x: int, y: int = 0, **kw: object) -> Villager:
    return Villager(vid, name, Coord(x, y), **kw)  # type: ignore[arg-type]


def kinds(events: Sequence[Event]) -> list[str]:
    return [e.kind for e in events]


def data(events: Sequence[Event], kind: str) -> list[dict[str, object]]:
    return [dict(e.data) for e in events if e.kind == kind]


def house(state: WorldState, bid: str = "b0", at: Coord = HOUSE_AT, kind: str = "hut") -> Building:
    building = Building(bid, kind, at, Ownership("personal", ("a",)), complete=True)
    state.buildings[bid] = building
    return building


def run(engine: Engine, state: WorldState, intents: Sequence[Intent], ticks: int) -> list[Event]:
    events = list(engine.step(state, intents)[1])
    for _ in range(ticks - 1):
        events += engine.step(state, [])[1]
    return events


# ---- core --------------------------------------------------------------------------------


@pytest.mark.req("REQ-SOC-021")
def test_watch_modes_and_start(life: Registry, make_world: MakeWorld) -> None:
    """AC1: the four modes exist; a StartWatch sets the field and emits watch_started."""
    assert WATCH_MODES == ("guard", "patrol", "follow", "keep_watch")
    state = make_world(ROWS, [person("a", "Ana", 0)])
    house(state)
    events = Engine(life).step(state, [StartWatch("a", "guard", "b0", 30)])[1]
    assert data(events, "watch_started") == [{"actor": "a", "mode": "guard", "target": "b0"}]
    assert state.villagers["a"].watch == Watch("guard", "b0", 30)


@pytest.mark.req("REQ-SOC-021")
def test_watch_lasts_its_minutes_then_ends_done(life: Registry, make_world: MakeWorld) -> None:
    """AC1: a watch lasts `minutes` (one-minute ticks here) and then ends with reason done."""
    state = make_world(ROWS, [person("a", "Ana", 0)])
    engine = Engine(life)
    events = run(engine, state, [StartWatch("a", "keep_watch", None, 5)], 4)
    assert state.villagers["a"].watch is not None
    assert "watch_ended" not in kinds(events)
    last = run(engine, state, [], 1)
    assert data(last, "watch_ended") == [
        {"actor": "a", "mode": "keep_watch", "target": None, "reason": "done"}
    ]
    assert last[0].tick == 4 and state.villagers["a"].watch is None


@pytest.mark.req("REQ-SOC-021")
def test_minutes_round_up_to_whole_ticks(make_world: MakeWorld, life: Registry) -> None:
    """AC1: with five-minute ticks, 12 minutes is 3 ticks."""
    config = EngineConfig(
        calendar=Calendar(tick_minutes=5, day_minutes=1440, seasons=(Season("year", 40),))
    )
    state = make_world(ROWS, [person("a", "Ana", 0)])
    Engine(life, config).step(state, [StartWatch("a", "keep_watch", None, 12)])
    assert state.villagers["a"].watch == Watch("keep_watch", None, 3)


@pytest.mark.req("REQ-SOC-021")
@pytest.mark.parametrize(
    ("intent", "reason", "kept"),
    [
        (Wait("a"), "intent", False),
        (MoveTo("a", Coord(3, 0)), "intent", False),
        (Sleep("a"), "sleep", False),
        (MoveTo("a", Coord(3, 0), keep_watch=True), None, True),
    ],
)
def test_other_intents_end_the_watch_but_a_watch_move_does_not(
    life: Registry,
    make_world: MakeWorld,
    intent: Intent,
    reason: str | None,
    kept: bool,
) -> None:
    """AC1: any other intent from the watcher ends the watch (reason sleep for Sleep); a move
    issued as part of the watch does not."""
    state = make_world(ROWS, [person("a", "Ana", 0)])
    house(state)
    engine = Engine(life)
    engine.step(state, [StartWatch("a", "patrol", "b0", 30)])
    events = engine.step(state, [intent])[1]
    ended = data(events, "watch_ended")
    if kept:
        assert not ended and state.villagers["a"].watch == Watch("patrol", "b0", 30)
    else:
        assert ended == [{"actor": "a", "mode": "patrol", "target": "b0", "reason": reason}]
        assert state.villagers["a"].watch is None


@pytest.mark.req("REQ-SOC-021")
def test_a_new_watch_replaces_the_old_one(life: Registry, make_world: MakeWorld) -> None:
    """AC1: re-planning from one watch to another ends the first with reason intent."""
    state = make_world(ROWS, [person("a", "Ana", 0), person("b", "Bo", 3)])
    house(state)
    engine = Engine(life)
    engine.step(state, [StartWatch("a", "guard", "b0", 30)])
    events = engine.step(state, [StartWatch("a", "follow", "b", 30)])[1]
    assert [e.data["reason"] for e in events if e.kind == "watch_ended"] == ["intent"]
    assert state.villagers["a"].watch == Watch("follow", "b", 31)


@pytest.mark.req("REQ-SOC-021")
def test_guard_and_keep_watch_are_stationary(life: Registry, make_world: MakeWorld) -> None:
    """AC1: starting to guard or keep watch halts a walker; patrol and follow keep walking."""
    for mode, target, stops in (
        ("guard", "b0", True),
        ("keep_watch", None, True),
        ("patrol", "b0", False),
        ("follow", "b", False),
    ):
        state = make_world(ROWS, [person("a", "Ana", 0), person("b", "Bo", 3)])
        house(state)
        engine = Engine(life)
        engine.step(state, [MoveTo("a", Coord(8, 0))])
        events = engine.step(state, [StartWatch("a", mode, target, 30)])[1]
        walker = state.villagers["a"]
        assert ("stopped" in kinds(events)) is stops
        assert (not walker.path) is stops


@pytest.mark.req("REQ-SOC-021")
@pytest.mark.parametrize(
    "intent",
    [
        StartWatch("a", "stare", None, 5),
        StartWatch("a", "guard", "nowhere", 5),
        StartWatch("a", "guard", None, 5),
        StartWatch("a", "patrol", "b", 5),
        StartWatch("a", "follow", "nobody", 5),
        StartWatch("a", "follow", "a", 5),
        StartWatch("a", "follow", "b0", 5),
        StartWatch("a", "keep_watch", "b", 5),
        StartWatch("a", "keep_watch", None, 0),
    ],
)
def test_bad_watches_are_rejected(
    life: Registry, make_world: MakeWorld, intent: StartWatch
) -> None:
    """AC1: a watch needs a known mode, the right kind of target and a positive length."""
    state = make_world(ROWS, [person("a", "Ana", 0), person("b", "Bo", 3)])
    house(state)
    events = Engine(life).step(state, [intent])[1]
    assert [e.kind for e in events] == ["intent_rejected"]
    assert state.villagers["a"].watch is None


@pytest.mark.req("REQ-SOC-021")
def test_following_ends_when_the_target_dies(life: Registry, make_world: MakeWorld) -> None:
    """AC1: the target dying ends a follow with target_gone."""
    state = make_world(ROWS, [person("a", "Ana", 0), person("b", "Bo", 2)])
    engine = Engine(life)
    engine.step(state, [StartWatch("a", "follow", "b", 30)])
    engine.kill(state, "b", "test", engine_sink(state))
    events = engine.step(state, [])[1]
    assert data(events, "watch_ended") == [
        {"actor": "a", "mode": "follow", "target": "b", "reason": "target_gone"}
    ]
    assert state.villagers["a"].watch is None


def engine_sink(state: WorldState) -> EventSink:
    return EventSink(state.tick)


@pytest.mark.req("REQ-SOC-021")
def test_a_dying_watcher_leaves_no_watch_behind(life: Registry, make_world: MakeWorld) -> None:
    """AC1: death removes the watcher; nothing else is emitted for the watch."""
    state = make_world(ROWS, [person("a", "Ana", 0)])
    engine = Engine(life)
    engine.step(state, [StartWatch("a", "keep_watch", None, 30)])
    engine.kill(state, "a", "test", engine_sink(state))
    assert "a" not in state.villagers


@pytest.mark.req("REQ-SOC-021")
def test_keep_watch_stays_awake_at_reduced_fatigue(life: Registry, make_world: MakeWorld) -> None:
    """AC1: a keeper's fatigue rises at keep_watch_fatigue_factor of the waking rate (1 per
    tick in the life pack); other needs are unchanged and it does not sleep."""
    for factor, expected in ((0.5, 5.0), (0.25, 2.5)):
        state = make_world(ROWS, [person("a", "Ana", 0), person("b", "Bo", 2)])
        engine = Engine(life, EngineConfig(keep_watch_fatigue_factor=factor))
        run(engine, state, [StartWatch("a", "keep_watch", None, 60)], 10)
        keeper, idle = state.villagers["a"], state.villagers["b"]
        assert keeper.activity is None
        assert keeper.needs["fatigue"] == expected and idle.needs["fatigue"] == 10.0
        assert keeper.needs["hunger"] == idle.needs["hunger"] == 10.0


@pytest.mark.req("REQ-SOC-021")
def test_other_watch_modes_tire_at_the_full_rate(life: Registry, make_world: MakeWorld) -> None:
    """AC1: only keep_watch is easier on fatigue; guarding is like standing around."""
    state = make_world(ROWS, [person("a", "Ana", 0)])
    house(state)
    run(Engine(life), state, [StartWatch("a", "guard", "b0", 60)], 10)
    assert state.villagers["a"].needs["fatigue"] == 10.0


@pytest.mark.req("REQ-SOC-021")
def test_engine_config_factor_is_validated() -> None:
    """AC1: keep_watch_fatigue_factor defaults to 0.5 and must be in [0, 1]."""
    assert EngineConfig().keep_watch_fatigue_factor == 0.5
    assert EngineConfig(keep_watch_fatigue_factor=0.0).keep_watch_fatigue_factor == 0.0
    assert EngineConfig(keep_watch_fatigue_factor=1.0).keep_watch_fatigue_factor == 1.0
    for bad in (-0.1, 1.1):
        with pytest.raises(ValueError, match="keep_watch_fatigue_factor must be in"):
            EngineConfig(keep_watch_fatigue_factor=bad)
    with pytest.raises(ValueError, match="finite"):
        EngineConfig(keep_watch_fatigue_factor=math.nan)


@pytest.mark.req("REQ-SOC-021")
def test_watch_is_in_snapshots_and_old_snapshots_load(
    life: Registry, make_world: MakeWorld
) -> None:
    """AC1: the watch survives to_dict/from_dict; a snapshot without it loads with watch None."""
    state = make_world(ROWS, [person("a", "Ana", 0)])
    house(state)
    Engine(life).step(state, [StartWatch("a", "patrol", "b0", 30)])
    saved = state.to_dict()
    assert saved["villagers"][0]["watch"] == {"mode": "patrol", "target": "b0", "until_tick": 30}
    assert WorldState.from_dict(saved).villagers["a"].watch == Watch("patrol", "b0", 30)
    assert WorldState.from_dict(saved).digest() == state.digest()
    del saved["villagers"][0]["watch"]
    assert WorldState.from_dict(saved).villagers["a"].watch is None


# ---- agents: config and catalog ----------------------------------------------------------


@pytest.mark.req("REQ-SOC-021")
def test_agent_config_defaults_and_validation() -> None:
    """AC2: watch_radius 12, watch_minutes 120 and patrol_radius 4; watch_radius must exceed
    witness_radius."""
    c = AgentConfig()
    assert (c.watch_radius, c.watch_minutes, c.patrol_radius, c.follow_distance) == (12, 120, 4, 2)
    assert c.watch_radius > c.witness_radius
    assert AgentConfig(witness_radius=6, watch_radius=7).watch_radius == 7
    cases = [
        ({"watch_radius": 6}, "watch_radius must exceed witness_radius"),
        ({"watch_minutes": 0}, "watch_minutes must be at least 1"),
        ({"patrol_radius": 0}, "patrol_radius must be at least 1"),
        ({"follow_distance": 0}, "follow_distance must be at least 1"),
    ]
    for change, message in cases:
        with pytest.raises(ValueError, match=message):
            AgentConfig(**change)  # type: ignore[arg-type]


@pytest.mark.req("REQ-SOC-021")
def test_catalog_has_watch_actions(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: guard and patrol take buildings, follow takes villagers, keep_watch takes none."""
    assert PLAN_ACTIONS == ACTIONS
    assert {"guard", "patrol", "follow", "keep_watch"} <= set(ACTIONS)
    state = make_world(ROWS, [person("a", "Ana", 0), person("b", "Bo", 3)])
    house(state, "b0", Coord(4, 0), kind="house")
    view = view_in(registry, state)
    catalog = catalog_for(view, state.villagers["a"])
    assert catalog.targets["guard"] == ("b0",)
    assert catalog.targets["patrol"] == ("b0",)
    assert catalog.targets["follow"] == ("b",)
    assert catalog.targets["keep_watch"] == ()
    lines = catalog.lines()
    for action in ("guard", "patrol", "follow", "keep_watch"):
        assert any(line.startswith(f"- {action}") for line in lines)
    assert not any(phrase in " ".join(lines).lower() for phrase in STEERING)

    def plan(action: str, target: str | None) -> Plan:
        return Plan(goal="g", steps=(Step(action=action, target=target),), reason="r")

    assert check_plan(plan("guard", "b0"), catalog, 5) is None
    assert check_plan(plan("patrol", "b0"), catalog, 5) is None
    assert check_plan(plan("follow", "b"), catalog, 5) is None
    assert check_plan(plan("keep_watch", None), catalog, 5) is None
    assert check_plan(plan("guard", "b"), catalog, 5) is not None
    assert check_plan(plan("follow", "b0"), catalog, 5) is not None
    assert check_plan(plan("guard", None), catalog, 5) is not None


def view_in(registry: Registry, state: WorldState, config: AgentConfig | None = None) -> View:
    config = config if config is not None else AgentConfig()
    ctx = Context.build(registry, default_config())
    return View(ctx, state, config, NodeIndex(state.nodes.values(), config.index_cell), {})


@pytest.mark.req("REQ-SOC-021")
def test_watchless_buildings_out_of_sight_are_not_offered(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: guard and patrol offer buildings in sight, the villager's own and their home."""
    state = make_world(["." * 60] * 4, [person("a", "Ana", 0), person("b", "Bo", 3)])
    house(state, "near", Coord(5, 0), kind="house")
    state.buildings["far"] = Building(
        "far", "house", Coord(40, 0), Ownership("communal"), complete=True
    )
    state.buildings["mine"] = Building(
        "mine", "house", Coord(45, 0), Ownership("personal", ("a",)), complete=True
    )
    state.buildings["home"] = Building(
        "home", "house", Coord(50, 0), Ownership("communal"), complete=True
    )
    state.villagers["a"].home = "home"
    catalog = catalog_for(view_in(registry, state), state.villagers["a"])
    assert catalog.targets["guard"] == ("home", "mine", "near")


# ---- agents: witnessing ------------------------------------------------------------------


def observe(social: Social, state: WorldState, event: Event) -> list[tuple[str, MemoryItem]]:
    return social.observe(state, [event], AgentConfig(), calendar=CALENDAR)


def taking(actor: str = "a") -> Event:
    return Event(
        5,
        0,
        "item_taken",
        {"actor": actor, "building": "s0", "item": "grain", "qty": 3, "ownership": "communal"},
    )


def watching(mode: str, vid: str, name: str, x: int, y: int) -> Villager:
    return person(vid, name, x, y, watch=Watch(mode, None, 99))


@pytest.mark.req("REQ-SOC-021")
def test_guard_extends_witness_radius(life: Registry, make_world: MakeWorld) -> None:
    """AC2: a slow take_unowned 10 tiles away is witnessed by a guard and a patroller, not by
    an idle villager, nor by one who follows or keeps watch (all equally far: it is the
    mode, not the distance, that decides); the guard's range ends at watch_radius."""
    thief = person("a", "Ana", 0)
    thief.watch = None
    state = make_world(
        ROWS,
        [
            thief,
            watching("guard", "g", "Gus", 10, 0),
            watching("patrol", "p", "Pia", 9, 1),
            watching("follow", "f", "Fay", 8, 2),
            watching("keep_watch", "k", "Kit", 7, 3),
            person("i", "Ida", 6, 4),
            person("n", "Ned", 3, 3),  # within witness_radius: sees it whatever it does
        ],
    )
    hut = Building("b0", "hut", Coord(1, 0), Ownership("personal", ("o",)), complete=True)
    hut.storage.add(life, "wood", 5)
    state.buildings["b0"] = hut
    engine = Engine(life)
    events = run(engine, state, [Take("a", "b0", "wood", 2)], 11)
    assert "take_unowned" in kinds(events)
    config = AgentConfig()
    assert config.witness_radius < 10 <= config.watch_radius
    added = Social().observe(state, events, config, calendar=CALENDAR)
    assert sorted({vid for vid, _ in added}) == ["g", "n", "p"]
    state.villagers["g"].pos = Coord(12, 0)
    assert "g" in {v for v, _ in Social().observe(state, events, config, calendar=CALENDAR)}
    state.villagers["g"].pos = Coord(13, 0)
    assert "g" not in {v for v, _ in Social().observe(state, events, config, calendar=CALENDAR)}


@pytest.mark.req("REQ-SOC-021")
def test_view_watchers_use_the_watch_radius(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: 'who could see you' counts a guard beyond witness_radius but an idle villager not."""
    state = make_world(
        ROWS,
        [
            person("a", "Ana", 0),
            watching("guard", "g", "Gus", 10, 0),
            person("i", "Ida", 10, 1),
            watching("follow", "f", "Fay", 10, 2),
        ],
    )
    view = view_in(registry, state)
    assert [v.id for v in view.watchers(state.villagers["a"])] == ["g"]


@pytest.mark.req("REQ-SOC-021")
def test_sleepers_witness_nothing(make_world: MakeWorld, registry: Registry) -> None:
    """AC3: a sleeping guard witnesses nothing, and is not among who could see you."""
    guard = watching("guard", "g", "Gus", 8, 0)
    guard.activity = Activity(SLEEP, SLEEP, None, 10.0, 0.0, 1.0)
    state = make_world(ROWS, [person("a", "Ana", 0), guard])
    state.buildings["s0"] = Building(
        "s0", "storehouse", Coord(2, 2), Ownership("communal"), complete=True
    )
    assert observe(Social(), state, taking()) == []
    assert view_in(registry, state).watchers(state.villagers["a"]) == []


# ---- agents: prompt ----------------------------------------------------------------------


@pytest.mark.req("REQ-SOC-021")
def test_nearby_shows_what_a_watcher_does_as_a_plain_fact(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: others see 'Fenn is guarding Cora's house' as a fact, with no advice."""
    state = make_world(
        ROWS,
        [
            person("a", "Ana", 0),
            person("c", "Cora", 2),
            person("f", "Fenn", 3, watch=Watch("guard", "b0", 99)),
            person("p", "Pia", 4, watch=Watch("patrol", "b0", 99)),
            person("t", "Tom", 5, watch=Watch("follow", "c", 99)),
            person("k", "Kit", 6, watch=Watch("keep_watch", None, 99)),
        ],
    )
    state.buildings["b0"] = Building(
        "b0", "house", Coord(8, 0), Ownership("personal", ("c",)), complete=True
    )
    state.buildings["b1"] = Building(
        "b1", "house", Coord(9, 0), Ownership("communal"), complete=True
    )
    state.villagers["p"].watch = Watch("patrol", "b1", 99)
    text = "\n".join(prompt._nearby(view_in(registry, state), state.villagers["a"]).lines)
    assert "Fenn (f), 3 steps away, guarding Cora's house (b0)" in text
    assert "Pia (p), 4 steps away, patrolling around the house b1" in text
    assert "Tom (t), 5 steps away, following Cora (c)" in text
    assert "Kit (k), 6 steps away, keeping watch" in text
    assert "Cora (c), 2 steps away, idle" in text


# ---- agents: executor --------------------------------------------------------------------


def drive(
    engine: Engine,
    state: WorldState,
    registry: Registry,
    vid: str,
    step: Step,
    ticks: int,
    config: AgentConfig | None = None,
    others: Callable[[int], list[Intent]] = lambda t: [],
) -> tuple[list[Event], Progress, list[Outcome]]:
    """Run `step` for `vid` as the controller would: ask when the villager has no path."""
    villager = state.villagers[vid]
    progress = begin(state.tick, villager, step)
    events: list[Event] = []
    outcomes: list[Outcome] = []
    for t in range(ticks):
        intents = others(t)
        if vid in state.villagers and not state.villagers[vid].path:
            outcome = advance(view_in(registry, state, config), villager, step, progress)
            outcomes.append(outcome)
            if outcome.decision is not None:
                intents.append(outcome.decision.intent)
            if outcome.done:
                break
        events += engine.step(state, intents)[1]
    return events, progress, outcomes


SHORT = AgentConfig(watch_minutes=20, patrol_radius=3)


@pytest.mark.req("REQ-SOC-021")
def test_guard_walks_to_the_building_then_stands_watch(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: guard walks up to the building, starts a watch there, stays put and is done when
    the watch has ended."""
    state = make_world(ROWS, [person("a", "Ana", 0)])
    building = house(state, kind="house")
    engine = Engine(registry, default_config())
    step = Step(action="guard", target="b0")
    events, _, outcomes = drive(engine, state, registry, "a", step, 80, SHORT)
    started = [e for e in events if e.kind == "watch_started"]
    assert [dict(e.data) for e in started] == [{"actor": "a", "mode": "guard", "target": "b0"}]
    watcher = state.villagers["a"]
    assert watcher.pos.manhattan(building.origin) <= 1 and watcher.watch is None
    assert data(events, "watch_ended")[0]["reason"] == "done"
    assert outcomes[-1].done
    started_at = started[0].tick
    assert all(e.kind != "moved" or e.tick < started_at for e in events)
    assert data(events, "watch_ended") and events[-1].tick >= started_at + 19


@pytest.mark.req("REQ-SOC-021")
def test_watch_step_is_done_once_it_ends_and_never_restarts(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: one StartWatch per step: a watch that ended ends the step, it is not renewed."""
    state = make_world(ROWS, [person("a", "Ana", 0)])
    engine = Engine(registry, default_config())
    step = Step(action="keep_watch")
    events, _, outcomes = drive(engine, state, registry, "a", step, 60, SHORT)
    assert kinds(events).count("watch_started") == 1
    assert outcomes[0].decision is not None
    assert isinstance(outcomes[0].decision.intent, StartWatch)
    assert outcomes[0].decision.intent.minutes == 20
    assert all(o.decision is None and not o.done for o in outcomes[1:-1])
    assert outcomes[-1].done


@pytest.mark.req("REQ-SOC-021")
def test_patrol_moves_without_ending_the_watch(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: over watch_minutes the patroller visits tiles within patrol_radius of the building
    and stays watching; a non-watch intent then ends the watch with reason intent."""
    state = make_world(ROWS, [person("a", "Ana", 9, 4)])
    building = house(state, kind="house")
    engine = Engine(registry, default_config())
    step = Step(action="patrol", target="b0")
    villager = state.villagers["a"]
    progress = begin(state.tick, villager, step)
    seen: set[Coord] = set()
    events: list[Event] = []
    for _ in range(19):
        if not villager.path:
            outcome = advance(view_in(registry, state, SHORT), villager, step, progress)
            assert outcome.decision is not None and not outcome.done
            intent = outcome.decision.intent
            assert isinstance(intent, (StartWatch, MoveTo))
            assert not isinstance(intent, MoveTo) or intent.keep_watch
            events += engine.step(state, [intent])[1]
        else:
            events += engine.step(state, [])[1]
        seen.add(villager.pos)
        assert villager.watch is not None and villager.watch.mode == "patrol"
    assert len(seen) >= 4
    ox, oy = building.origin
    assert all(max(abs(c.x - ox), abs(c.y - oy)) <= SHORT.patrol_radius + 1 for c in seen)
    assert "watch_ended" not in kinds(events)
    ended = engine.step(state, [Wait("a")])[1]
    assert data(ended, "watch_ended")[0]["reason"] == "intent"


@pytest.mark.req("REQ-SOC-021")
def test_patrol_reissues_its_leg_while_walking_and_fails_with_nowhere_to_go(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: asked again mid-leg (urgent), patrol repeats the same move, so the controller's
    redundancy filter drops it; with every waypoint blocked it fails."""
    state = make_world(ROWS, [person("a", "Ana", 9, 4)])
    house(state, kind="house")
    engine = Engine(registry, default_config())
    step = Step(action="patrol", target="b0")
    villager = state.villagers["a"]
    progress = begin(0, villager, step)
    view = view_in(registry, state, SHORT)
    first = advance(view, villager, step, progress)
    assert isinstance(first.decision and first.decision.intent, StartWatch)
    engine.step(state, [first.decision.intent])  # type: ignore[union-attr]
    leg = advance(view_in(registry, state, SHORT), villager, step, progress)
    assert leg.decision is not None and isinstance(leg.decision.intent, MoveTo)
    engine.step(state, [leg.decision.intent])
    assert villager.path
    again = advance(view_in(registry, state, SHORT), villager, step, progress)
    assert again.decision is not None and again.decision.intent == leg.decision.intent

    walls = make_world(["~" * 24] * 8, [person("a", "Ana", 9, 4)])
    house(walls, kind="house")
    walls.villagers["a"].watch = Watch("patrol", "b0", 99)
    stuck = advance(
        view_in(registry, walls, SHORT),
        walls.villagers["a"],
        step,
        Progress(issued=True),
    )
    assert stuck.failed == "nowhere to patrol around b0"


@pytest.mark.req("REQ-SOC-021")
def test_follow_stays_close(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: the follower stays within 2 tiles of a walking target, and the watch ends with
    target_gone, and the step is done, if the target dies."""
    state = make_world(ROWS, [person("a", "Ana", 0, 0), person("b", "Bo", 1, 0)])
    engine = Engine(registry, default_config())
    step = Step(action="follow", target="b")
    follower = state.villagers["a"]
    progress = begin(0, follower, step)
    long = AgentConfig(watch_minutes=60)
    target = state.villagers["b"]
    for t in range(20):
        intents: list[Intent] = []
        if not follower.path:
            outcome = advance(view_in(registry, state, long), follower, step, progress)
            if outcome.decision is not None:
                intents.append(outcome.decision.intent)
        if t < 18:
            intents.append(MoveTo("b", Coord(min(23, target.pos.x + 1), 0)))
        engine.step(state, intents)
        assert follower.pos.manhattan(target.pos) <= 2
        assert follower.watch is not None
    assert follower.pos.x >= 10  # it came along, it did not just wait
    engine.kill(state, "b", "test", engine_sink(state))
    events = engine.step(state, [])[1]
    assert data(events, "watch_ended")[0]["reason"] == "target_gone"
    assert advance(view_in(registry, state, long), follower, step, progress).done


@pytest.mark.req("REQ-SOC-021")
def test_follow_hops_toward_the_target_and_waits_when_close(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: a follower far from the target hops one tile toward them with a watch move; once
    close it does nothing."""
    state = make_world(ROWS, [person("a", "Ana", 0, 0), person("b", "Bo", 8, 0)])
    follower = state.villagers["a"]
    step = Step(action="follow", target="b")
    progress = Progress(issued=True)
    follower.watch = Watch("follow", "b", 99)
    out = advance(view_in(registry, state, SHORT), follower, step, progress)
    assert out.decision is not None and isinstance(out.decision.intent, MoveTo)
    assert out.decision.intent.keep_watch
    assert out.decision.intent.target.manhattan(follower.pos) == 1
    assert out.decision.target == "b"
    follower.pos = Coord(7, 0)  # close enough: nothing to do, and no failure
    assert advance(view_in(registry, state, SHORT), follower, step, progress) == Outcome()


# ---- agents: controller ------------------------------------------------------------------


class Script:
    def __init__(self, make: Callable[[Villager], Decision | None]) -> None:
        self.make = make

    def decide(self, view: View, villager: Villager) -> Decision | None:
        return self.make(villager)


class Idle:
    def decide(self, view: View, villager: Villager) -> Decision | None:
        return None


@pytest.mark.req("REQ-SOC-021")
def test_a_follower_is_asked_again_next_tick_while_others_idle_longer(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: nothing to do this tick (close enough) must not park a follower for idle_ticks,
    or it would lose the target; other villagers keep the idle pause."""
    state = make_world(
        ROWS,
        [
            person("a", "Ana", 0),
            person("b", "Bo", 3),
            person("c", "Cy", 4, watch=Watch("guard", "b0", 99)),
        ],
    )
    state.villagers["a"].watch = Watch("follow", "b", 99)
    config = AgentConfig()
    ctrl = Controller(
        Context.build(registry, default_config()),
        config,
        WatchMind(lambda v: None, on_watch=lambda vid: vid in ("a", "c")),
        Idle(),
    )
    assert ctrl.intents(state) == []
    assert ctrl.memory["a"].idle_until == state.tick + 1
    assert ctrl.memory["b"].idle_until == state.tick + config.idle_ticks
    assert ctrl.memory["c"].idle_until == state.tick + config.idle_ticks


@pytest.mark.req("REQ-SOC-021")
def test_a_watch_ends_when_the_plan_moves_on_to_rest(life: Registry, make_world: MakeWorld) -> None:
    """AC1: the watch belongs to its step. A guard who re-plans onto `rest` (a Wait the
    controller used to swallow) has the Wait sent, so the watch ends with reason intent on
    the next tick; watch moves and a watcher's own idle carry-on are untouched."""
    state = make_world(
        ROWS,
        [person("a", "Ana", 0), person("b", "Bo", 3), person("c", "Cy", 5), person("d", "Di", 7)],
    )
    house(state)
    engine = Engine(life)
    for vid, mode, target in (("a", "guard", "b0"), ("b", "guard", "b0"), ("c", "patrol", "b0")):
        engine.step(state, [StartWatch(vid, mode, target, 30)])
    state.villagers["d"].watch = None

    def decide(v: Villager) -> Decision | None:
        if v.id == "a":
            return Decision(Wait(v.id))  # rest
        if v.id == "b":
            return None  # the guard step carrying on
        if v.id == "c":
            return Decision(MoveTo(v.id, Coord(6, 0), keep_watch=True), target="b0")
        return Decision(Wait(v.id))  # a rester with no watch: nothing to send

    mind = WatchMind(decide, on_watch=lambda vid: vid in ("b", "c"))
    ctrl = Controller(Context.build(life, default_config()), AgentConfig(), mind, mind)
    intents = ctrl.intents(state)
    assert sorted((i.actor, i.kind) for i in intents) == [("a", "wait"), ("c", "move_to")]
    events = engine.step(state, intents)[1]
    assert data(events, "watch_ended") == [
        {"actor": "a", "mode": "guard", "target": "b0", "reason": "intent"}
    ]
    assert state.villagers["a"].watch is None
    assert state.villagers["b"].watch is not None and state.villagers["c"].watch is not None


class WatchMind(Script):
    """A stub mind that also says whether its current step is a watch step."""

    def __init__(
        self, make: Callable[[Villager], Decision | None], on_watch: Callable[[str], bool] | bool
    ) -> None:
        super().__init__(make)
        self.on_watch = on_watch

    def on_watch_step(self, vid: str) -> bool:
        return self.on_watch(vid) if callable(self.on_watch) else self.on_watch


def watching_world(life: Registry, make_world: MakeWorld, mode: str) -> tuple[Engine, WorldState]:
    state = make_world(ROWS, [person("a", "Ana", 9, 4)])
    house(state)
    engine = Engine(life)
    engine.step(state, [StartWatch("a", mode, "b0", 60)])
    return engine, state


def controlled(life: Registry, mind: Script) -> Controller:
    config = AgentConfig()
    return Controller(Context.build(life, default_config()), config, mind, mind)


@pytest.mark.req("REQ-SOC-021")
def test_a_redundant_plain_move_still_ends_a_patrol(life: Registry, make_world: MakeWorld) -> None:
    """AC1: a patroller mid-leg re-plans onto a plain move to the same end tile; the
    controller drops redundant moves, but the watch must end with reason intent."""
    engine, state = watching_world(life, make_world, "patrol")
    leg = Coord(14, 4)
    engine.step(state, [MoveTo("a", leg, keep_watch=True)])
    assert state.villagers["a"].path and state.villagers["a"].watch is not None

    def plain(v: Villager) -> Decision | None:
        return Decision(MoveTo(v.id, leg), target="b0")

    ctrl = controlled(life, WatchMind(plain, on_watch=False))
    ctrl.memory["a"] = Memory()
    state.villagers["a"].watch = Watch("patrol", "b0", 99)
    # urgent, so a walking villager is asked again
    state.villagers["a"].needs["hunger"] = AgentConfig().urgent_at["eat"]
    intents = ctrl.intents(state)
    assert [i.kind for i in intents] == ["move_to"]
    events = engine.step(state, intents)[1]
    assert [e.data["reason"] for e in events if e.kind == "watch_ended"] == ["intent"]
    assert state.villagers["a"].path  # still on its way there


@pytest.mark.req("REQ-SOC-021")
def test_a_plan_with_nothing_to_do_ends_the_watch(life: Registry, make_world: MakeWorld) -> None:
    """AC1: a guard whose re-plan finishes at once (no decision) has the watch ended by a
    Wait."""
    engine, state = watching_world(life, make_world, "guard")
    ctrl = controlled(life, WatchMind(lambda v: None, on_watch=False))
    intents = ctrl.intents(state)
    assert [(i.actor, i.kind) for i in intents] == [("a", "wait")]
    events = engine.step(state, intents)[1]
    assert [e.data["reason"] for e in events if e.kind == "watch_ended"] == ["intent"]


@pytest.mark.req("REQ-SOC-021")
def test_a_guard_on_its_step_keeps_the_watch_across_ticks(
    life: Registry, make_world: MakeWorld
) -> None:
    """AC1: regression: a mind on a watch step that carries on (no decision) sends nothing
    and the watch lasts; a patrol's watch move passes through."""
    engine, state = watching_world(life, make_world, "guard")
    ctrl = controlled(life, WatchMind(lambda v: None, on_watch=True))
    for _ in range(5):
        assert controller_intents(ctrl, state) == []
        ctrl.memory["a"].idle_until = 0
        engine.step(state, [])
        assert state.villagers["a"].watch is not None
    patrol = controlled(
        life,
        WatchMind(lambda v: Decision(MoveTo(v.id, Coord(12, 4), keep_watch=True)), on_watch=True),
    )
    assert [i.kind for i in controller_intents(patrol, state)] == ["move_to"]


def controller_intents(ctrl: Controller, state: WorldState) -> list[Intent]:
    return ctrl.intents(state)
