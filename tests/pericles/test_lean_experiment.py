"""The lean demo village (M3b; REQ-EXP-010)."""

import dataclasses
from pathlib import Path

import pytest

from pericles.experiment.config import Experiment, load_experiment
from pericles.experiment.launch import advance, start
from pericles.experiment.rundir import RunDirectory
from pericles.llm.config import LLMConfig

EXPERIMENTS = Path(__file__).parents[2] / "experiments"
LEAN = (EXPERIMENTS / "lean-village.yaml", EXPERIMENTS / "lean-village-mistral.yaml")
OPPORTUNISTS = {"greta", "hugo"}
DAYS = 3


def scripted_only(experiment: Experiment) -> Experiment:
    """The same village with every model mind replaced by the scripted one, and no LLM."""
    population = tuple(v.model_copy(update={"model": None}) for v in experiment.population)
    return dataclasses.replace(experiment, population=population, llm=LLMConfig())


@pytest.mark.req("REQ-EXP-010")
@pytest.mark.parametrize("path", LEAN, ids=lambda p: p.stem)
def test_lean_experiments_load_with_the_lean_conditions(path: Path) -> None:
    """AC1: eight villagers, private houses from tick 0, a board, the opportunist on for two."""
    experiment = load_experiment(path)
    assert len(experiment.population) == 8
    assert experiment.agents.house_ownership == "personal"
    assert experiment.agents.scripted.opportunist is True
    houses = [b for b in experiment.buildings if b.kind == "house"]
    assert houses and all(b.ownership == "personal" and b.owner for b in houses)
    assert any(b.kind == experiment.engine.board_building for b in experiment.buildings)
    scripted = {v.id for v in experiment.population if v.model is None}
    assert scripted == OPPORTUNISTS  # the rule applies to every scripted adult
    assert experiment.agents.scripted.opportunist_take_qty > 0


@pytest.mark.req("REQ-EXP-010")
def test_the_two_lean_files_differ_only_in_the_model() -> None:
    """AC1: llama and mistral run the same village."""
    llama, mistral = (load_experiment(p) for p in LEAN)
    assert llama.buildings == mistral.buildings
    assert llama.map == mistral.map
    assert llama.agents == mistral.agents
    assert [v.model_copy(update={"model": None}) for v in llama.population] == [
        v.model_copy(update={"model": None}) for v in mistral.population
    ]


@pytest.mark.req("REQ-EXP-010")
def test_lean_village_is_hungry_but_survivable(tmp_path: Path) -> None:
    """AC1/AC2: scripted-only, nobody starves before day 3, hunger bites, and an opportunist steals.

    With no models every adult is scripted, so the rule applies to all of them here; in the
    live files only Greta and Hugo are scripted."""
    experiment = scripted_only(load_experiment(LEAN[0]))
    session = start(experiment, tmp_path / "run")
    peak = 0.0
    for day in range(1, DAYS + 1):  # sample hunger at each day's end
        state = advance(session, day)
        peak = max(peak, *(v.needs["hunger"] for v in state.villagers.values()))
    session.run_dir.close()
    run_dir = RunDirectory.open(tmp_path / "run")
    events = list(run_dir.event_log.events())
    run_dir.close()
    deaths = [e for e in events if e.kind == "died"]
    assert deaths == [], [dict(e.data) for e in deaths]
    template: dict[str, str] = {}
    thefts = []
    for e in events:
        if e.kind == "plan_made":
            template[str(e.data["actor"])] = str(e.data["template"])
        elif e.kind == "take_unowned" and template.get(str(e.data["actor"])) == "opportunist":
            thefts.append(e)
    assert thefts, "the opportunist never took from a private store"
    assert peak > experiment.agents.act_at["eat"]
