import os
import shutil
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from pericles.experiment.config import experiment_from_mapping, load_experiment
from pericles.experiment.launch import advance, start
from pericles.experiment.rundir import RunDirectory
from pericles.llm.calls import CallLog
from pericles.llm.fake import FakeBackend

GOLDEN = Path(__file__).parent
UPDATE = os.environ.get("PERICLES_UPDATE_GOLDEN") == "1"


def _record(config: str, tmp_path_factory: pytest.TempPathFactory) -> tuple[str, Path]:
    out = tmp_path_factory.mktemp("golden") / "rec"
    session = start(load_experiment(GOLDEN / config), out)
    advance(session)
    session.close()
    run = RunDirectory.open(out)
    digest = run.event_log.digest()
    run.close()
    return digest, out


@pytest.fixture(scope="module")
def recorded(tmp_path_factory: pytest.TempPathFactory) -> tuple[str, Path]:
    """The record leg, run once for the module."""
    return _record("village.yaml", tmp_path_factory)


@pytest.fixture(scope="module")
def recorded_intent(tmp_path_factory: pytest.TempPathFactory) -> tuple[str, Path]:
    """The intent-mode record leg (ADR-0026), run once for the module."""
    return _record("village-intent.yaml", tmp_path_factory)


def _check_replay(config: str, pinned: Path, recorded: tuple[str, Path], tmp_path: Path) -> None:
    """Replay the recorded cache: no backend call, the same event log, then the pinned digest."""
    digest, out = recorded
    if UPDATE and os.environ.get("CI"):
        pytest.fail("PERICLES_UPDATE_GOLDEN must not be set in CI")
    cache = tmp_path / "cache.sqlite"
    shutil.copy(out / "llm_cache" / "responses.sqlite", cache)
    raw = cast(dict[str, Any], yaml.safe_load((GOLDEN / config).read_text("utf-8")))
    raw["llm"].update({"cache": "replay", "cache_from": str(cache)})
    session = start(experiment_from_mapping(raw, GOLDEN), tmp_path / "replay")
    advance(session)
    backends = session.gateway.backends
    assert backends
    assert sum(len(cast(FakeBackend, b).calls) for b in backends.values()) == 0
    assert session.gateway.calls is not None
    assert not [r for r in session.gateway.calls.records() if r.kind == "embed"]  # all hits
    session.close()
    replayed = RunDirectory.open(tmp_path / "replay")
    assert replayed.event_log.digest() == digest
    recorded_run = RunDirectory.open(out)
    llm = [r for r in recorded_run.read_metrics() if r.metric.startswith("llm_calls")]
    recorded_run.close()
    assert llm and llm == [r for r in replayed.read_metrics() if r.metric.startswith("llm_calls")]
    replayed.close()
    if UPDATE:
        pinned.write_text(digest + "\n", encoding="utf-8")
        pytest.skip("golden digest updated; re-run without PERICLES_UPDATE_GOLDEN")
    assert digest == pinned.read_text(encoding="utf-8").strip()


@pytest.mark.req("REQ-NFR-001")
def test_golden_run_digest_is_pinned_and_replay_reproduces_it(
    recorded: tuple[str, Path], tmp_path: Path
) -> None:
    """AC1: same config, seed and LLM cache in replay mode give the identical event-log hash."""
    _check_replay("village.yaml", GOLDEN / "village.digest", recorded, tmp_path)


@pytest.mark.req("REQ-NFR-001")
def test_intent_golden_digest_is_pinned_and_replay_reproduces_it(
    recorded_intent: tuple[str, Path], tmp_path: Path
) -> None:
    """AC1: an intent-mode run replays to the identical event-log hash from its cache."""
    _check_replay(
        "village-intent.yaml", GOLDEN / "village-intent.digest", recorded_intent, tmp_path
    )


@pytest.mark.req("REQ-AGT-013")
@pytest.mark.req("REQ-AGT-014")
def test_intent_golden_exercises_both_paths_and_a_failure(
    recorded_intent: tuple[str, Path],
) -> None:
    """AC4 (013) / AC1, AC3 (014): the pinned intent run holds a scorer decision, a social LLM
    intention, an invalid answer that was retried, and an intention that failed."""
    _, out = recorded_intent
    run = RunDirectory.open(out)
    events = list(run.event_log.events())
    run.close()
    chosen = [e for e in events if e.kind == "intent_chosen"]
    assert any(e.data["decided_by"] == "scorer" for e in chosen)
    assert any(e.data["decided_by"] == "llm" and e.data["kind"] == "talk" for e in chosen)
    assert any(e.kind == "plan_invalid" for e in events)
    assert any(e.kind == "intent_failed" for e in events)
    assert not any(e.kind == "plan_made" for e in events)


def test_golden_run_exercises_plans_retries_and_steps(recorded: tuple[str, Path]) -> None:
    _, out = recorded
    run = RunDirectory.open(out)
    events = list(run.event_log.events())
    run.close()
    kinds = [e.kind for e in events]
    assert kinds.count("plan_made") >= 4
    assert "plan_step" in kinds
    assert kinds.count("reflected") >= 1
    calls = CallLog(out / "llm_calls.sqlite")
    assert any(r.kind == "embed" and r.valid for r in calls.records())
    calls.close()
    assert any(e.kind == "reflection_invalid" and e.data["actor"] == "cora" for e in events)
    invalid = next(
        i for i, e in enumerate(events) if e.kind == "plan_invalid" and e.data["actor"] == "cora"
    )
    assert any(e.kind == "plan_made" and e.data["actor"] == "cora" for e in events[invalid:])


@pytest.mark.req("REQ-SOC-001")
@pytest.mark.req("REQ-SOC-002")
def test_golden_run_covers_a_trade_and_a_promise(recorded: tuple[str, Path]) -> None:
    """SOC-001 AC4 / SOC-002 AC1: the pinned run holds a dialogue that ended in a trade the
    engine executed, and one that ended in a promise it recorded."""
    _, out = recorded
    run = RunDirectory.open(out)
    events = list(run.event_log.events())
    run.close()
    kinds = [e.kind for e in events]
    assert kinds.count("trade_executed") >= 1
    assert kinds.count("promise_made") >= 1
    assert kinds.count("dialogue_turn") >= 6
    ended = [o for e in events if e.kind == "dialogue_ended" for o in e.data["outcomes"]]
    assert {"trade", "promise"} <= set(ended)
