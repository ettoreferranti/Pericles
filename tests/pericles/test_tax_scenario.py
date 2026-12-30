"""The tax scenario: an unfinished communal mill and a goal to build it (M3f; REQ-EXP-014)."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from pericles.core.state import WorldState
from pericles.experiment.config import (
    ExperimentError,
    build_world,
    experiment_from_mapping,
    load_experiment,
)

EXPERIMENTS = Path(__file__).parents[2] / "experiments"
TWINS = (
    ("lean-village-assembly-intent.yaml", "lean-village-tax.yaml"),
    ("lean-village-assembly-intent-mistral.yaml", "lean-village-tax-mistral.yaml"),
)

# Initial-state digests of every experiment that existed before `complete` and `goals` were added,
# computed with the unmodified code: build_world(load_experiment(path)).digest().
REFERENCE_DIGESTS: dict[str, str] = json.loads(
    (Path(__file__).parent / "data" / "experiment_initial_digests.json").read_text()
)

MINIMAL: dict[str, Any] = {
    "seed": 3,
    "map": {
        "width": 24,
        "height": 24,
        "bands": [{"terrain": "grass", "share": 0.7}, {"terrain": "forest", "share": 0.3}],
        "start_terrain": "grass",
        "start_radius": 4,
        "feature_size": 8,
    },
    "population": [
        {"id": "a", "name": "A", "sex": "female", "age_days": 200, "skills": {"foraging": 5}},
    ],
    "run": {"days": 2, "snapshot_every_days": 1},
}


def mapping(**extra: object) -> dict[str, Any]:
    data = copy.deepcopy(MINIMAL)
    data.update(extra)
    return data


@pytest.mark.req("REQ-EXP-014")
def test_unfinished_starting_site_is_placed_with_nothing_delivered(tmp_path: Path) -> None:
    """AC1: `complete: false` places a site, as a meeting would, with nothing delivered."""
    experiment = experiment_from_mapping(
        mapping(
            buildings=[
                {"kind": "board", "ownership": "communal"},
                {"kind": "mill", "ownership": "communal", "complete": False},
            ]
        ),
        tmp_path,
    )
    world = build_world(experiment)
    board, mill = world.buildings["b0"], world.buildings["b1"]
    assert board.complete and board.work_done == float(
        experiment.registry.buildings["board"].build_work
    )
    assert (mill.kind, mill.complete, mill.work_done) == ("mill", False, 0.0)
    assert mill.ownership.kind == "communal" and mill.ownership.owners == ()
    assert not mill.storage.items and not mill.storage.tools
    assert experiment.resolved["buildings"][1]["complete"] is False
    assert "complete" not in experiment.resolved["buildings"][0]


@pytest.mark.req("REQ-EXP-014")
@pytest.mark.parametrize(
    ("building", "where"),
    [
        (
            {"kind": "mill", "ownership": "communal", "complete": False, "stock": {"wood": 1}},
            "stock",
        ),
        (
            {"kind": "house", "ownership": "personal", "owner": "a", "complete": False},
            "complete",
        ),
        ({"kind": "mill", "ownership": "communal", "complete": "no"}, "complete"),
    ],
)
def test_unfinished_site_must_be_communal_and_unstocked(
    tmp_path: Path, building: dict[str, Any], where: str
) -> None:
    """AC1: an unfinished starting site is communal and unstocked, else a config error."""
    with pytest.raises(ExperimentError, match=rf"buildings\[0\]\.{where}"):
        experiment_from_mapping(mapping(buildings=[building]), tmp_path)


@pytest.mark.req("REQ-EXP-014")
def test_scenario_goals_are_in_state_and_round_trip(tmp_path: Path) -> None:
    """AC2: top-level `goals` become scenario goals in the starting state and round-trip."""
    experiment = experiment_from_mapping(
        mapping(goals=["Build the mill", "Keep the peace"]), tmp_path
    )
    world = build_world(experiment)
    assert [(g.id, g.text, g.meeting, g.tick) for g in world.goals.values()] == [
        ("goal-1", "Build the mill", "scenario", 0),
        ("goal-2", "Keep the peace", "scenario", 0),
    ]
    assert world.next_goal == 2
    assert WorldState.from_dict(world.to_dict()).digest() == world.digest()
    again = experiment_from_mapping(copy.deepcopy(experiment.resolved), tmp_path)
    assert again.goals == experiment.goals
    with pytest.raises(ExperimentError, match=r"goals"):
        experiment_from_mapping(mapping(goals="Build the mill"), tmp_path)
    with pytest.raises(ExperimentError, match=r"goals\[0\]"):
        experiment_from_mapping(mapping(goals=[3]), tmp_path)


def stripped(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text())
    assert isinstance(data, dict)
    return data


@pytest.mark.req("REQ-EXP-014")
@pytest.mark.parametrize(("intent", "tax"), TWINS, ids=lambda t: t)
def test_tax_twins_differ_from_the_intent_twins_only_by_the_mill_and_the_goal(
    intent: str, tax: str
) -> None:
    """AC3: the tax twins are the intent twins plus an unfinished communal mill and its goal."""
    base, scenario = stripped(EXPERIMENTS / intent), stripped(EXPERIMENTS / tax)
    mill = scenario["buildings"].pop()
    goals = scenario.pop("goals")
    assert mill == {"kind": "mill", "ownership": "communal", "complete": False}
    assert goals == ["Build the mill"]
    assert scenario == base
    experiment = load_experiment(EXPERIMENTS / tax)
    cost = experiment.registry.buildings["mill"].cost
    weight = sum(experiment.registry.items[item].weight * qty for item, qty in cost.items())
    assert weight > experiment.engine.carry_limit  # no one villager can carry it all


@pytest.mark.req("REQ-EXP-014")
def test_existing_experiments_load_unchanged() -> None:
    """AC4: every earlier experiment builds the same initial state as before this change."""
    existing = sorted(
        p.name for p in EXPERIMENTS.glob("*.yaml") if not p.name.startswith("lean-village-tax")
    )
    assert existing == sorted(REFERENCE_DIGESTS)
    for name, digest in REFERENCE_DIGESTS.items():
        assert build_world(load_experiment(EXPERIMENTS / name)).digest() == digest, name
