import copy
from pathlib import Path
from typing import Any

import pytest

from pericles.core.engine import Engine
from pericles.core.geometry import Coord
from pericles.core.intents import Converse, Craft, TradeOutcome
from pericles.experiment.config import (
    Experiment,
    ExperimentError,
    build_world,
    experiment_from_mapping,
    load_experiment,
)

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
    with pytest.raises(ExperimentError) as error:
        experiment_from_mapping(data, Path("."))
        build_world(experiment_from_mapping(data, Path(".")))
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
