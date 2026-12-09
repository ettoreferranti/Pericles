"""The lean demo village (M3b; REQ-EXP-010)."""

import dataclasses
from pathlib import Path

import pytest

from pericles.experiment.config import Experiment, load_experiment
from pericles.experiment.launch import start
from pericles.experiment.rundir import RunDirectory
from pericles.experiment.runner import run
from pericles.llm.config import LLMConfig

EXPERIMENTS = Path(__file__).parents[2] / "experiments"
LEAN = (EXPERIMENTS / "lean-village.yaml", EXPERIMENTS / "lean-village-mistral.yaml")
OPPORTUNISTS = {"greta", "hugo"}
DAYS = 3
SEEDS = (1, 2, 3)
STEP = 10  # ticks between hunger samples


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
    """AC1/AC2: scripted-only, on seeds 1-3 at least half the adults reach the eat threshold
    by the end of day 2 and nobody starves before day 3; an opportunist takes at least once.

    This does NOT show Greta or Hugo stealing. With no models every adult is scripted, so the
    rule applies to all of them here, and the takes seen are by whoever it fired for. Scripted
    foragers are never empty-handed, so in the live files (where only Greta and Hugo are
    scripted) the opportunist may not fire at all: the live runs are the evidence for that.
    """
    thefts = 0
    for seed in SEEDS:
        base = load_experiment(LEAN[0])
        experiment = scripted_only(
            dataclasses.replace(base, seed=seed, resolved={**base.resolved, "seed": seed})
        )
        run_dir = tmp_path / f"seed{seed}"
        session = start(experiment, run_dir)
        per_day = experiment.engine.calendar.ticks_per_day
        threshold = experiment.agents.act_at["eat"]
        hungry: set[str] = set()
        state = session.state
        for until in range(STEP, DAYS * per_day + 1, STEP):  # sample hunger every STEP ticks
            state = run(
                session.run_dir,
                session.engine,
                state,
                session.controller,
                until,
                per_day,
                authority=None,
            )
            if until <= 2 * per_day:
                hungry |= {v.id for v in state.villagers.values() if v.needs["hunger"] >= threshold}
        session.run_dir.close()
        reopened = RunDirectory.open(run_dir)
        events = list(reopened.event_log.events())
        reopened.close()
        assert 2 * len(hungry) >= len(experiment.population), (seed, hungry)
        assert [e for e in events if e.kind == "died"] == [], seed
        template: dict[str, str] = {}
        for e in events:
            if e.kind == "plan_made":
                template[str(e.data["actor"])] = str(e.data["template"])
            elif e.kind == "take_unowned" and template.get(str(e.data["actor"])) == "opportunist":
                thefts += 1
    assert thefts, "no opportunist ever took from a private store on seeds 1-3"
