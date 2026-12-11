"""The lean assembly demo (M3d; REQ-EXP-012)."""

import dataclasses
from pathlib import Path

import pytest

from pericles.experiment.config import Experiment, load_experiment
from pericles.experiment.launch import start
from pericles.experiment.rundir import RunDirectory
from pericles.experiment.runner import run
from pericles.llm.config import LLMConfig

EXPERIMENTS = Path(__file__).parents[2] / "experiments"
ASSEMBLY = (
    EXPERIMENTS / "lean-village-assembly.yaml",
    EXPERIMENTS / "lean-village-assembly-mistral.yaml",
)
LAW = (EXPERIMENTS / "lean-village-law.yaml", EXPERIMENTS / "lean-village-law-mistral.yaml")
DAYS = 3
STORE_BERRIES = 52  # 8 adults x 4.0/h x 24 h / 15 nutrition, rounded up: about one village-day
LAW_BUDGET = 40.0


def without_model(experiment: Experiment) -> Experiment:
    """The experiment with every villager's model blanked, to compare files across models."""
    population = tuple(v.model_copy(update={"model": None}) for v in experiment.population)
    return dataclasses.replace(experiment, population=population)


def scripted_only(experiment: Experiment) -> Experiment:
    """The same village with every model mind replaced by the scripted one, and no LLM."""
    return dataclasses.replace(without_model(experiment), llm=LLMConfig())


@pytest.mark.req("REQ-EXP-012")
@pytest.mark.parametrize("path", ASSEMBLY, ids=lambda p: p.stem)
def test_assembly_experiments_load_with_the_assembly_and_a_stocked_store(path: Path) -> None:
    """AC1: the lean law village with a daily assembly and a complete, stocked communal store."""
    experiment = load_experiment(path)
    assert len(experiment.population) == 8
    assert experiment.engine.assembly_enabled is True
    assert experiment.engine.assembly_every_days == 1
    assert experiment.engine.village_store_building == "storehouse"
    stores = [b for b in experiment.buildings if b.kind == "storehouse"]
    assert len(stores) == 1 and stores[0].ownership == "communal"
    assert stores[0].stock == {"berries": STORE_BERRIES}
    assert experiment.llm.budget_per_adult_day == LAW_BUDGET


@pytest.mark.req("REQ-EXP-012")
def test_the_assembly_files_add_only_the_assembly_and_the_store_to_the_law_village() -> None:
    """AC1: the assembly files are the M3c law village plus the assembly and the storehouse."""
    for law_path, assembly_path in zip(LAW, ASSEMBLY, strict=True):
        law, assembly = load_experiment(law_path), load_experiment(assembly_path)
        assert [b for b in assembly.buildings if b.kind != "storehouse"] == list(law.buildings)
        assert assembly.map == law.map
        assert assembly.agents == law.agents
        assert assembly.population == law.population
        assert assembly.llm == law.llm
        assert assembly.laws == law.laws
        assert assembly.engine == dataclasses.replace(
            law.engine,
            assembly_enabled=True,
            assembly_every_days=1,
            village_store_building="storehouse",
        )


@pytest.mark.req("REQ-EXP-012")
def test_the_two_assembly_files_differ_only_in_the_model() -> None:
    """AC1: llama and mistral run the same assembly village."""
    llama, mistral = (load_experiment(p) for p in ASSEMBLY)
    assert llama.buildings == mistral.buildings
    assert llama.map == mistral.map
    assert llama.agents == mistral.agents
    assert llama.engine == mistral.engine
    assert without_model(llama).population == without_model(mistral).population


@pytest.mark.req("REQ-EXP-012")
@pytest.mark.parametrize("path", ASSEMBLY, ids=lambda p: p.stem)
def test_assembly_village_scripted_only_holds_three_failed_sittings(
    path: Path, tmp_path: Path
) -> None:
    """AC2: scripted-only for 3 days, the storehouse holds 52 berries at tick 0, three
    assemblies are called and each fails for want of a quorum (scripted adults never attend),
    and nobody starves."""
    experiment = scripted_only(load_experiment(path))
    run_dir = tmp_path / "run"
    session = start(experiment, run_dir)
    stores = [b for b in session.state.buildings.values() if b.kind == "storehouse"]
    assert [b.storage.to_dict()["items"] for b in stores] == [{"berries": STORE_BERRIES}]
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
    called = [e for e in events if e.kind == "meeting_called"]
    assert [e.data.get("assembly") for e in called] == [True] * DAYS
    failed = [e for e in events if e.kind == "meeting_failed"]
    assert [e.data["reason"] for e in failed] == ["no_quorum"] * DAYS
    assert [e.data["meeting"] for e in failed] == [e.data["meeting"] for e in called]
    assert [e for e in events if e.kind == "died"] == []
