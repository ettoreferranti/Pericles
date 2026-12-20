"""Intent mode is wired, is the default, and old runs and configs stay plan mode (M3e)."""

from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from pericles.agents.config import AgentConfig, stored_config
from pericles.agents.intentmind import IntentMind, intent_minds
from pericles.agents.planmind import PlanMind, plan_minds
from pericles.agents.social import Social
from pericles.experiment.config import experiment_from_mapping, load_experiment
from pericles.experiment.defaults import default_agent_config
from pericles.experiment.launch import advance, reopen, start
from pericles.experiment.rundir import RunDirectory
from pericles.llm.types import Request, Result

FIXTURES = Path(__file__).parent / "fixtures"
GOLDEN = Path(__file__).parents[1] / "golden"
EXPERIMENTS = Path(__file__).parents[2] / "experiments"


def _complete(requests: Sequence[Request]) -> list[Result]:
    raise AssertionError("no LLM call expected")


def _tiny() -> dict[str, Any]:
    raw = cast(dict[str, Any], yaml.safe_load((GOLDEN / "village.yaml").read_text("utf-8")))
    raw["agents"] = {}  # the golden pins plan mode; these tests take the default
    return raw


@pytest.mark.req("REQ-AGT-013")
def test_intent_mode_builds_intent_minds() -> None:
    """AC1: with mind_mode intent every model key gets an IntentMind; plan mode keeps PlanMind."""
    social = Social()
    intent = intent_minds(["b", "a"], _complete, AgentConfig(mind_mode="intent"), 1, social, None)
    assert sorted(intent) == ["a", "b"]
    assert all(type(m) is IntentMind for m in intent.values())
    plan = plan_minds(["a"], _complete, AgentConfig(mind_mode="plan"), 1, social, None)
    assert type(plan["a"]) is PlanMind


@pytest.mark.req("REQ-AGT-013")
@pytest.mark.parametrize(("mode", "kind"), [("intent", IntentMind), ("plan", PlanMind)])
def test_a_run_builds_the_minds_of_its_mode(tmp_path: Path, mode: str, kind: type) -> None:
    """AC1: starting an experiment builds one mind per model key, of the configured mode."""
    raw = _tiny()
    raw["agents"] = {"mind_mode": mode}
    session = start(experiment_from_mapping(raw, GOLDEN), tmp_path / "run")
    try:
        assert session.controller.minds
        assert all(type(m) is kind for m in session.controller.minds.values())
    finally:
        session.close()


@pytest.mark.req("REQ-AGT-014")
def test_intent_is_the_default_mode() -> None:
    """AC4: the default is intent; the default settings file agrees with AgentConfig()."""
    assert AgentConfig().mind_mode == "intent"
    assert default_agent_config() == AgentConfig()


@pytest.mark.req("REQ-AGT-014")
def test_user_yaml_without_mind_mode_is_intent() -> None:
    """AC4: a user config with no mind_mode gets the new default, not plan."""
    raw = _tiny()
    raw["agents"] = {}
    assert experiment_from_mapping(raw, GOLDEN).agents.mind_mode == "intent"


@pytest.mark.req("REQ-AGT-014")
def test_m3d_config_without_mind_mode_still_runs_plan_mode(tmp_path: Path) -> None:
    """AC4: a run's stored resolved config written before M3e has no mind_mode; reopening it
    runs plan mode, so recorded runs replay."""
    stored = yaml.safe_load((FIXTURES / "m3d_resolved_agents.yaml").read_text("utf-8"))
    assert "mind_mode" not in stored["agents"]
    assert stored_config(stored)["agents"]["mind_mode"] == "plan"
    assert (
        experiment_from_mapping(stored_config({**_tiny(), **stored}), GOLDEN).agents.mind_mode
        == "plan"
    )
    assert stored_config({"agents": {"mind_mode": "intent"}})["agents"]["mind_mode"] == "intent"
    raw = _tiny()
    raw["llm"]["cache"] = "record"
    out = tmp_path / "run"
    session = start(experiment_from_mapping(raw, GOLDEN), out)
    advance(session)  # leaves the snapshots a resume needs
    session.close()
    assert (
        yaml.safe_load((out / "config.yaml").read_text("utf-8"))["agents"]["mind_mode"] == "intent"
    )
    config = yaml.safe_load((out / "config.yaml").read_text("utf-8"))
    del config["agents"]["mind_mode"]  # as an M3d run dir has it
    (out / "config.yaml").write_text(yaml.safe_dump(config, sort_keys=True), encoding="utf-8")
    again = reopen(out)
    try:
        assert again.experiment.agents.mind_mode == "plan"
        assert again.experiment.resolved["agents"]["mind_mode"] == "plan"
    finally:
        again.close()
    run = RunDirectory.open(out)
    run.close()


@pytest.mark.req("REQ-AGT-014")
def test_stored_config_with_mind_mode_is_kept(tmp_path: Path) -> None:
    """AC4: a stored config that names its mode (intent) is reopened as that mode."""
    raw = _tiny()
    out = tmp_path / "run"
    session = start(experiment_from_mapping(raw, GOLDEN), out)
    advance(session)  # leaves the snapshots a resume needs
    session.close()
    again = reopen(out)
    try:
        assert again.experiment.agents.mind_mode == "intent"
    finally:
        again.close()


@pytest.mark.req("REQ-AGT-014")
def test_every_existing_experiment_is_pinned_to_plan() -> None:
    """AC4: every experiment config except the intent twins keeps plan mode (M2-M3d)."""
    paths = sorted(EXPERIMENTS.glob("*.yaml"))
    assert len(paths) >= 11
    for path in paths:
        if path.stem.endswith("intent") or "-intent-" in path.stem:
            continue
        if path.stem.startswith("lean-village-tax"):  # the M3f tax twins copy the intent twins
            continue
        assert load_experiment(path).agents.mind_mode == "plan", path.name


def _m3d_run_dir(tmp_path: Path) -> Path:
    """A run directory whose config.yaml is as an M3d run wrote it: no `agents.mind_mode`."""
    raw = _tiny()
    raw["agents"] = yaml.safe_load((FIXTURES / "m3d_resolved_agents.yaml").read_text("utf-8"))[
        "agents"
    ]
    assert "mind_mode" not in raw["agents"]
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    return tmp_path


@pytest.mark.req("REQ-AGT-014")
def test_m3d_run_dir_config_is_plan_on_every_reader(tmp_path: Path) -> None:
    """AC4: the stored M3d config reads as plan mode through `stored_config` (replay, resume,
    metrics) and builds a plan-mode experiment."""
    run = _m3d_run_dir(tmp_path)
    stored = RunDirectory(run).config  # the file as written, which the readers then resolve
    assert "mind_mode" not in stored["agents"]
    assert stored_config(stored)["agents"]["mind_mode"] == "plan"
    experiment = experiment_from_mapping(stored_config(stored), GOLDEN)
    assert experiment.agents.mind_mode == "plan"
    assert experiment.resolved["agents"]["mind_mode"] == "plan"
