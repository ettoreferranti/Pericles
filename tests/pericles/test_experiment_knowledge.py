import copy
from pathlib import Path
from typing import Any

import pytest

from pericles.core.buildings import Building, Ownership
from pericles.core.construction import site_problem
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import EventSink
from pericles.core.geometry import Coord
from pericles.core.inspection import inspect_store
from pericles.core.intents import (
    Construct,
    Converse,
    Craft,
    Deliver,
    Deposit,
    PlaceBuilding,
    Take,
    TradeOutcome,
)
from pericles.experiment.config import (
    Experiment,
    ExperimentError,
    build_world,
    experiment_from_mapping,
    load_experiment,
)
from pericles.experiment.launch import advance, reopen, start

BASE: dict[str, Any] = {
    "seed": 5,
    "map": {
        "width": 24,
        "height": 24,
        "bands": [{"terrain": "grass", "share": 1.0}],
        "start_terrain": "grass",
        "start_radius": 4,
        "feature_size": 8,
    },
    "population": [
        {"id": "ada", "name": "Ada", "sex": "female", "age_days": 200, "knowledge": ["mint_coins"]},
        {"id": "bram", "name": "Bram", "sex": "male", "age_days": 200},
    ],
    "knowledge": {"restricted": ["mint_coins"]},
    "buildings": [{"kind": "mint", "ownership": "communal"}],
    "run": {"days": 2, "snapshot_every_days": 1},
}


def experiment(**changes: Any) -> Experiment:
    data = copy.deepcopy(BASE)
    data.update(changes)
    return experiment_from_mapping(data, Path("."))


def mint_world(exp: Experiment) -> tuple[Engine, Any, str]:
    state = build_world(exp)
    engine = Engine(exp.registry, exp.engine, exp.restricted)
    (mint_id,) = state.buildings
    origin = state.buildings[mint_id].origin
    for villager in state.villagers.values():
        villager.pos = origin
        villager.inventory.add(exp.registry, "gold_ore", 2)
    return engine, state, mint_id


@pytest.mark.req("REQ-SOC-003")
def test_restricted_recipes_need_personal_knowledge() -> None:
    """AC3: a restricted recipe is not in the common manual; only who knows it can craft it."""
    exp = experiment()
    engine, state, mint = mint_world(exp)
    _, events = engine.step(
        state, [Craft("ada", "mint_coins", mint), Craft("bram", "mint_coins", mint)]
    )
    rejected = {e.data["actor"]: e.data["reason"] for e in events if e.kind == "intent_rejected"}
    assert rejected == {"bram": "locked"}
    assert state.villagers["ada"].activity is not None


@pytest.mark.req("REQ-SOC-003")
def test_without_a_knowledge_section_everything_is_in_the_manual() -> None:
    """AC3: the default is the full manual."""
    data = copy.deepcopy(BASE)
    del data["knowledge"]
    exp = experiment_from_mapping(data, Path("."))
    assert exp.restricted == frozenset()
    engine, state, mint = mint_world(exp)
    _, events = engine.step(state, [Craft("bram", "mint_coins", mint)])
    assert not [e for e in events if e.kind == "intent_rejected"]


@pytest.mark.req("REQ-ECO-003")
def test_starting_buildings_are_placed_complete_near_the_start() -> None:
    """AC3: whether a Mint exists at the start is an experiment parameter; in list order."""
    exp = experiment(
        buildings=[
            {"kind": "mint", "ownership": "communal"},
            {"kind": "mint", "ownership": "personal", "owner": "ada"},
        ]
    )
    state = build_world(exp)
    first, second = state.buildings["b0"], state.buildings["b1"]
    assert (first.kind, first.complete, first.ownership.kind) == ("mint", True, "communal")
    assert (second.complete, second.ownership.owners) == (True, ("ada",))
    assert state.next_building == 2
    centre = build_world(experiment(buildings=[])).tilemap.start()
    assert centre.manhattan(first.origin) <= centre.manhattan(second.origin)
    assert centre.manhattan(first.origin) <= 1
    tiles = {Coord(first.origin.x + dx, first.origin.y + dy) for dx in (0, 1) for dy in (0, 1)}
    other = {Coord(second.origin.x + dx, second.origin.y + dy) for dx in (0, 1) for dy in (0, 1)}
    assert not tiles & other
    assert build_world(experiment(buildings=[])).buildings == {}


@pytest.mark.req("REQ-ECO-003")
def test_coins_are_minted_only_from_gold_ore_at_a_mint() -> None:
    """AC1: coins come from the minting recipe at a Mint, from gold ore, and nowhere else."""
    exp = experiment()
    registry = exp.registry
    assert [r.id for r in registry.recipes.values() if "coin" in r.outputs] == ["mint_coins"]
    assert not [a.id for a in registry.actions.values() if "coin" in a.outputs]
    assert registry.recipes["mint_coins"].building == "mint"
    assert registry.recipes["mint_coins"].inputs == {"gold_ore": 1}
    engine, state, mint = mint_world(exp)
    state.villagers["ada"].inventory.remove("gold_ore", 2)
    _, events = engine.step(state, [Craft("ada", "mint_coins", mint)])
    assert [e.data["reason"] for e in events if e.kind == "intent_rejected"] == ["missing_inputs"]
    state.villagers["ada"].inventory.add(registry, "gold_ore", 1)
    engine.step(state, [Craft("ada", "mint_coins", mint)])
    for _ in range(200):
        if state.villagers["ada"].inventory.count("coin"):
            break
        engine.step(state, [])
    assert state.villagers["ada"].inventory.count("coin") == 20
    assert state.villagers["ada"].inventory.count("gold_ore") == 0


@pytest.mark.req("REQ-ECO-003")
def test_coins_trade_like_any_item() -> None:
    """AC2: coins are part of an ordinary trade bundle."""
    exp = experiment()
    registry = exp.registry
    state = build_world(exp)
    state.villagers["bram"].pos = state.villagers["ada"].pos
    state.villagers["ada"].inventory.add(registry, "coin", 20)
    state.villagers["bram"].inventory.add(registry, "berries", 4)
    engine = Engine(registry, exp.engine, exp.restricted)
    trade = TradeOutcome((("coin", 10),), (("berries", 4),))
    _, events = engine.step(state, [Converse("ada", "bram", "buy?", (trade,))])
    assert [e for e in events if e.kind == "trade_executed"]
    assert state.villagers["ada"].inventory.count("coin") == 10
    assert state.villagers["bram"].inventory.count("coin") == 10
    assert state.villagers["ada"].inventory.count("berries") == 4


@pytest.mark.req("REQ-SOC-003")
@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {"knowledge": {"restricted": ["mint_coins", "nope"]}},
            "knowledge.restricted[1]: unknown id 'nope'",
        ),
        (
            {"knowledge": {"restricted": ["berries"]}},
            "knowledge.restricted[0]: unknown id 'berries'",
        ),
        ({"knowledge": {"extra": []}}, "knowledge"),
        (
            {"buildings": [{"kind": "nope", "ownership": "communal"}]},
            "buildings[0].kind: unknown building 'nope'",
        ),
        (
            {
                "buildings": [
                    {"kind": "mint", "ownership": "communal"},
                    {"kind": "mint", "ownership": "personal"},
                ]
            },
            "buildings[1].owner: a personal building needs an owner",
        ),
        (
            {"buildings": [{"kind": "mint", "ownership": "personal", "owner": "zed"}]},
            "buildings[0].owner: unknown villager 'zed'",
        ),
        ({"buildings": [{"kind": "mint", "ownership": "shared"}]}, "buildings[0].ownership"),
        (
            {"buildings": [{"kind": "mint", "ownership": "communal", "owner": "ada"}]},
            "buildings[0].owner",
        ),
        ({"buildings": "mint"}, "buildings: expected a list"),
    ],
)
def test_bad_knowledge_and_building_entries_fail(changes: dict[str, Any], message: str) -> None:
    """AC3: unknown restricted ids and malformed starting buildings are reported by path."""
    with pytest.raises(ExperimentError) as error:
        experiment(**changes)
    assert str(error.value).startswith(message)


@pytest.mark.req("REQ-ECO-003")
def test_no_free_place_near_the_start_fails() -> None:
    """AC3: a starting building that fits nowhere is an error naming its entry."""
    data = copy.deepcopy(BASE)
    data["map"]["width"] = 2
    data["map"]["height"] = 2
    data["map"]["start_radius"] = 1
    data["buildings"] = [{"kind": "mint", "ownership": "communal"}] * 2
    exp = experiment_from_mapping(data, Path("."))
    with pytest.raises(ExperimentError) as error:
        build_world(exp)
    assert str(error.value) == "buildings[1]: no free place near the start"


@pytest.mark.req("REQ-ECO-003")
def test_the_llm_village_starts_with_a_mint_only_ada_can_use() -> None:
    """AC3: the shipped LLM village restricts minting to Ada and starts with a communal Mint."""
    exp = load_experiment(Path(__file__).parents[2] / "experiments" / "llm-village.yaml")
    assert exp.restricted == {"mint_coins"}
    assert [(b.kind, b.ownership) for b in exp.buildings] == [("mint", "communal")]
    knowers = [v.id for v in exp.population if "mint_coins" in v.knowledge]
    assert knowers == ["ada"]
    assert [b.kind for b in build_world(exp).buildings.values()] == ["mint"]


def free_origin(exp: Experiment, state: Any, kind: str, after: int = 0) -> Coord:
    ctx = Context.build(exp.registry, exp.engine)
    definition = exp.registry.buildings[kind]
    centre = state.tilemap.start()
    for y in range(centre.y, state.tilemap.height - 2):
        for x in range(centre.x + after, state.tilemap.width - 3):
            if site_problem(ctx, state, definition, Coord(x, y)) is None:
                return Coord(x, y)
    raise AssertionError("no free origin")


def finished_by_the_engine(kind: str) -> Any:
    """A `kind` building built by a villager through place, deliver and construct."""
    exp = experiment(buildings=[], knowledge={}, engine={"carry_limit": 1000})
    state = build_world(exp)
    engine = Engine(exp.registry, exp.engine)
    builder = state.villagers["ada"]
    definition = exp.registry.buildings[kind]
    for item, qty in definition.cost.items():
        builder.inventory.add(exp.registry, item, qty)
    origin = free_origin(exp, state, kind)
    builder.pos = origin
    _, events = engine.step(state, [PlaceBuilding("ada", kind, origin, "communal")])
    assert [e.kind for e in events] == ["site_placed"]
    for item, qty in definition.cost.items():
        engine.step(state, [Deliver("ada", "b0", item, qty)])
    engine.step(state, [Construct("ada", "b0")])
    for _ in range(definition.build_work + 5):
        if state.buildings["b0"].complete:
            break
        engine.step(state, [])
    return state.buildings["b0"]


@pytest.mark.req("REQ-ECO-003")
@pytest.mark.parametrize("kind", ["mint", "storehouse"])
def test_a_starting_building_equals_one_the_engine_finished(kind: str) -> None:
    """AC3: a starting building is in the state a finished construction leaves."""
    built = finished_by_the_engine(kind).to_dict()
    assert built["complete"]
    start = build_world(experiment(buildings=[{"kind": kind, "ownership": "communal"}]))
    placed = start.buildings["b0"].to_dict()
    for field in ("id", "origin"):
        built.pop(field)
        placed.pop(field)
    assert placed == built


@pytest.mark.req("REQ-ECO-003")
def test_the_resolved_experiment_round_trips_knowledge_and_buildings() -> None:
    """AC3: a run resumed from its resolved config has the same restricted ids and buildings."""
    exp = experiment(
        buildings=[
            {"kind": "mint", "ownership": "communal"},
            {"kind": "storehouse", "ownership": "personal", "owner": "bram"},
        ]
    )
    again = experiment_from_mapping(exp.resolved, Path("."))
    assert again.restricted == exp.restricted == {"mint_coins"}
    assert again.buildings == exp.buildings
    assert len(again.buildings) == 2
    assert build_world(again).to_dict()["buildings"] == build_world(exp).to_dict()["buildings"]


@pytest.mark.req("REQ-ECO-003")
def test_a_starting_store_takes_deposits_and_gives_them_back() -> None:
    """AC3: a starting storehouse works as a store at once."""
    exp = experiment(buildings=[{"kind": "storehouse", "ownership": "communal"}])
    state = build_world(exp)
    engine = Engine(exp.registry, exp.engine)
    ada = state.villagers["ada"]
    ada.pos = state.buildings["b0"].origin
    ada.inventory.add(exp.registry, "berries", 3)
    _, events = engine.step(state, [Deposit("ada", "b0", "berries", 3)])
    assert [e.kind for e in events] == ["item_deposited"]
    assert state.buildings["b0"].storage.count("berries") == 3
    _, events = engine.step(state, [Take("ada", "b0", "berries", 2)])
    assert not [e for e in events if e.kind == "intent_rejected"]
    assert (ada.inventory.count("berries"), state.buildings["b0"].storage.count("berries")) == (
        2,
        1,
    )


@pytest.mark.req("REQ-ECO-003")
def test_site_problem_names_why_a_building_cannot_stand() -> None:
    """AC3: out of bounds, bad terrain, occupied, and free."""
    exp = experiment(buildings=[], knowledge={})
    state = build_world(exp)
    ctx = Context.build(exp.registry, exp.engine)
    mint = exp.registry.buildings["mint"]
    assert site_problem(ctx, state, mint, Coord(23, 23)) == "out_of_bounds"
    assert site_problem(ctx, state, mint, Coord(-1, 0)) == "out_of_bounds"
    origin = free_origin(exp, state, "mint")
    assert site_problem(ctx, state, mint, origin) is None
    state.buildings["x"] = Building("x", "mint", origin, Ownership("communal"), complete=True)
    assert site_problem(ctx, state, mint, origin) == "occupied"
    palisade = exp.registry.buildings["palisade"]
    spot = free_origin(exp, state, "palisade", after=5)
    state.villagers["ada"].pos = spot
    assert site_problem(ctx, state, palisade, spot) == "occupied"
    assert site_problem(ctx, state, mint, spot) is None
    node = next(iter(state.nodes.values()))
    assert site_problem(ctx, state, mint, node.pos) == "occupied"


@pytest.mark.req("REQ-ECO-003")
def test_site_problem_rejects_unwalkable_terrain() -> None:
    """AC3: a footprint on water is a bad terrain."""
    data = copy.deepcopy(BASE)
    data["map"]["bands"] = [
        {"terrain": "water", "share": 0.3},
        {"terrain": "grass", "share": 0.7},
    ]
    exp = experiment_from_mapping(data, Path("."))
    state = build_world(exp)
    ctx = Context.build(exp.registry, exp.engine)
    mint = exp.registry.buildings["mint"]
    problems = {site_problem(ctx, state, mint, Coord(x, y)) for x in range(22) for y in range(22)}
    assert "bad_terrain" in problems


@pytest.mark.req("REQ-SOC-003")
def test_reopening_a_run_keeps_restricted_knowledge_and_the_starting_mint(tmp_path: Path) -> None:
    """AC3: a run continued from its directory still restricts minting and has its Mint."""
    out = tmp_path / "out"
    session = start(experiment_from_mapping(copy.deepcopy(BASE), tmp_path), out)
    advance(session)
    assert "mint_coins" in session.engine.context.locked
    session.close()
    again = reopen(out)
    assert "mint_coins" in again.engine.context.locked
    assert again.experiment.restricted == {"mint_coins"}
    assert again.state.buildings["b0"].kind == "mint"
    again.close()


STOCKED = [{"kind": "house", "ownership": "personal", "owner": "ada", "stock": {"berries": 5}}]


@pytest.mark.req("REQ-EXP-010")
def test_a_starting_building_can_be_stocked() -> None:
    """AC1: a building's `stock` lands in its storage at tick 0."""
    state = build_world(experiment(buildings=STOCKED))
    assert state.buildings["b0"].storage.totals() == {"berries": 5}


@pytest.mark.req("REQ-EXP-010")
@pytest.mark.parametrize(
    ("stock", "message"),
    [
        ({"nope": 1}, "buildings[0].stock: unknown item 'nope'"),
        ({"berries": 0}, "buildings[0].stock"),
        ({"berries": 999}, "buildings[0].stock: more than the building holds"),
    ],
)
def test_a_bad_stock_is_rejected_by_path(stock: dict[str, int], message: str) -> None:
    """AC1: unknown items, a zero quantity and an overfull store are config errors."""
    entry = {**STOCKED[0], "stock": stock}
    with pytest.raises(ExperimentError, match=message.replace("[", r"\[").replace("]", r"\]")):
        experiment(buildings=[entry])


@pytest.mark.req("REQ-EXP-010")
def test_the_owner_baseline_includes_the_starting_stock() -> None:
    """AC1: the first view is seeded after stocking: no false loss, real loss found."""
    state = build_world(experiment(buildings=STOCKED))
    house = state.buildings["b0"]
    quiet = EventSink(0)
    inspect_store(state, "ada", house, quiet)
    assert [e for e in quiet.events if e.kind == "loss_discovered"] == []
    house.storage.remove("berries", 3)
    found = EventSink(1)
    inspect_store(state, "ada", house, found)
    losses = [e for e in found.events if e.kind == "loss_discovered"]
    assert len(losses) == 1 and losses[0].data["items"] == {"berries": 3}
