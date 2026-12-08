"""The lean law demo and its imposed-law variant (M3c; REQ-EXP-011)."""

import dataclasses
from pathlib import Path

import pytest

from pericles.experiment.config import Experiment, load_experiment
from pericles.experiment.launch import start
from pericles.experiment.rundir import RunDirectory
from pericles.experiment.runner import run
from pericles.llm.config import LLMConfig

EXPERIMENTS = Path(__file__).parents[2] / "experiments"
LAW = (EXPERIMENTS / "lean-village-law.yaml", EXPERIMENTS / "lean-village-law-mistral.yaml")
IMPOSED = (
    EXPERIMENTS / "lean-village-imposed.yaml",
    EXPERIMENTS / "lean-village-imposed-mistral.yaml",
)
LEAN = (EXPERIMENTS / "lean-village.yaml", EXPERIMENTS / "lean-village-mistral.yaml")
DAYS = 3
SEEDS = (1, 2, 3)
ENACT_DAY, ENACT_HOUR = 2, 6  # the schedule is 1-based, as the chronicle's "Day 2"
LAW_BUDGET = 40.0  # calls per adult per day; the M3b lean village keeps the default 30 (ADR-0024)


def without_model(experiment: Experiment) -> Experiment:
    """The experiment with every villager's model blanked, to compare files across models."""
    population = tuple(v.model_copy(update={"model": None}) for v in experiment.population)
    return dataclasses.replace(experiment, population=population)


def scripted_only(experiment: Experiment) -> Experiment:
    """The same village with every model mind replaced by the scripted one, and no LLM."""
    return dataclasses.replace(without_model(experiment), llm=LLMConfig())


@pytest.mark.req("REQ-EXP-011")
@pytest.mark.parametrize("path", (*LAW, *IMPOSED), ids=lambda p: p.stem)
def test_law_experiments_load_with_a_town_hall_from_tick_0(path: Path) -> None:
    """AC1: the lean village with a complete communal town hall that meetings are held at."""
    experiment = load_experiment(path)
    assert len(experiment.population) == 8
    assert experiment.engine.town_hall_building == "town_hall"
    halls = [b for b in experiment.buildings if b.kind == "town_hall"]
    assert len(halls) == 1 and halls[0].ownership == "communal"
    assert any(b.kind == experiment.engine.board_building for b in experiment.buildings)


@pytest.mark.req("REQ-EXP-011")
def test_the_law_files_add_only_the_town_hall_to_the_lean_village() -> None:
    """AC1: the law files are the lean village plus the town hall, and nothing else."""
    for lean_path, law_path in zip(LEAN, LAW, strict=True):
        lean, law = load_experiment(lean_path), load_experiment(law_path)
        assert [b for b in law.buildings if b.kind != "town_hall"] == list(lean.buildings)
        assert law.map == lean.map
        assert law.agents == lean.agents
        assert law.population == lean.population
        assert (
            dataclasses.replace(law.llm, budget_per_adult_day=lean.llm.budget_per_adult_day)
            == lean.llm
        )
        assert law.laws == lean.laws


@pytest.mark.req("REQ-EXP-011")
@pytest.mark.parametrize("path", (*LAW, *IMPOSED), ids=lambda p: p.stem)
def test_law_experiments_budget_forty_calls_per_adult_day(path: Path) -> None:
    """AC4: the live check is held to a three-day mean of at most 40 calls per adult per day;
    the M3b lean village keeps the default."""
    assert load_experiment(path).llm.budget_per_adult_day == LAW_BUDGET
    for lean_path in LEAN:
        assert (
            load_experiment(lean_path).llm.budget_per_adult_day == LLMConfig().budget_per_adult_day
        )


@pytest.mark.req("REQ-EXP-011")
def test_the_two_law_files_differ_only_in_the_model() -> None:
    """AC1: llama and mistral run the same law village."""
    for pair in (LAW, IMPOSED):
        llama, mistral = (load_experiment(p) for p in pair)
        assert llama.buildings == mistral.buildings
        assert llama.map == mistral.map
        assert llama.agents == mistral.agents
        assert llama.engine == mistral.engine
        assert llama.laws == mistral.laws
        assert without_model(llama).population == without_model(mistral).population


@pytest.mark.req("REQ-EXP-011")
def test_the_imposed_files_add_only_the_authority_law() -> None:
    """AC3: "No taking from a store you may not use", fined on detection, from day 2."""
    for law_path, imposed_path in zip(LAW, IMPOSED, strict=True):
        law, imposed = load_experiment(law_path), load_experiment(imposed_path)
        assert law.laws.initial == () and law.laws.schedule == ()
        assert imposed.laws.initial == ()
        (change,) = imposed.laws.schedule
        per_day = imposed.engine.calendar.ticks_per_day
        assert change.op == "enact"
        assert change.tick == (ENACT_DAY - 1) * per_day + ENACT_HOUR * per_day // 24
        assert change.law is not None
        assert change.law.text == "No taking from a store you may not use."
        assert change.law.mode == "on_detection"
        assert change.law.rule is not None
        assert change.law.rule.hook == "forbid" and change.law.rule.action == "take"
        assert change.law.rule.scope is not None and change.law.rule.scope.not_may_use is True
        assert change.law.penalty is not None
        assert change.law.penalty.kind == "fine"
        assert change.law.penalty.items == (("berries", 3),)
        assert change.law.penalty.beneficiary == "authority"
        assert imposed.buildings == law.buildings and imposed.agents == law.agents
        assert imposed.population == law.population and imposed.map == law.map


@pytest.mark.req("REQ-EXP-011")
def test_imposed_village_scripted_only_survives_and_breaks_the_law(tmp_path: Path) -> None:
    """AC2/AC3: scripted-only on seeds 1-3, the authority law is enacted at its tick, the
    opportunist's takes break it at least once, no meeting is held, and nobody starves before
    day 3."""
    violations = 0
    for seed in SEEDS:
        base = load_experiment(IMPOSED[0])
        experiment = scripted_only(
            dataclasses.replace(base, seed=seed, resolved={**base.resolved, "seed": seed})
        )
        run_dir = tmp_path / f"seed{seed}"
        session = start(experiment, run_dir)
        per_day = experiment.engine.calendar.ticks_per_day
        run(
            session.run_dir,
            session.engine,
            session.state,
            session.controller,
            DAYS * per_day,
            per_day,
            authority=session.authority,
        )
        session.run_dir.close()
        reopened = RunDirectory.open(run_dir)
        events = list(reopened.event_log.events())
        reopened.close()
        enacted = [e for e in events if e.kind == "law_enacted"]
        assert [e.tick for e in enacted] == [per_day + ENACT_HOUR * per_day // 24], seed
        assert [e for e in events if e.kind.startswith("meeting_")] == [], seed
        assert [e for e in events if e.kind == "died"] == [], seed
        violations += sum(1 for e in events if e.kind == "law_violation")
    assert violations, "no law_violation on seeds 1-3"
