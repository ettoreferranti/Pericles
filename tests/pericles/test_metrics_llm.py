import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from pericles.analysis.metrics import Row, budget_line, llm_usage
from pericles.experiment.cli import main
from pericles.experiment.config import load_experiment
from pericles.experiment.launch import advance, start
from pericles.llm.calls import CallRecord
from pericles.llm.config import LLMConfig

pytestmark = pytest.mark.req("REQ-NFR-004")
PER_DAY = 10
REST = json.dumps({"goal": "rest", "steps": [{"action": "rest", "qty": 1}], "reason": "tired"})
THOUGHT = json.dumps({"memories": [{"text": "A quiet day.", "importance": 5}]})
REPLIES = [
    {"kind": "plan", "replies": [REST]},
    {"kind": "reflection", "replies": [THOUGHT]},
]
EXPERIMENT: dict[str, Any] = {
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
        {"id": "a", "name": "A", "sex": "female", "age_days": 200},
        {"id": "b", "name": "B", "sex": "male", "age_days": 200},
    ],
    "run": {"days": 1, "snapshot_every_days": 1},
    "llm": {
        "backends": {"f": {"kind": "fake", "replies": "replies.yaml"}},
        "models": {"m": {"backend": "f", "name": "fake-m"}},
        "assign": {"m": 1.0},
        "embedder": {"backend": "f", "name": "fake-embed"},
    },
}


def call(tick: int, kind: str = "plan", *, valid: bool = True, cached: bool = False) -> CallRecord:
    return CallRecord(
        tick, "a", kind, "m", "fake", "fake-m", "h", 1, 1, 0.0, valid, None, 0, cached, None, ""
    )


def rows_of(rows: list[Row], metric: str) -> dict[int, float]:
    return {r.day: r.value for r in rows if r.metric == metric}


def test_llm_calls_per_adult_per_day_excludes_embeddings_and_counts_retries() -> None:
    """AC1: calls per adult per day count every logged generation call, retries and invalid
    outputs included, but not embedding calls; no adults gives 0."""
    base = [Row(0, "adults", 2.0), Row(1, "adults", 4.0), Row(2, "adults", 0.0)]
    calls = [
        call(0),
        call(3, "reflection"),
        call(4, "embed"),
        call(9, "plan", valid=False),  # an invalid output still cost a call
        call(9, "plan"),  # the retry
        call(10),
        call(11, "embed"),
        call(25),  # a day with no adults
    ]
    rows = llm_usage(base, calls, PER_DAY)
    assert rows_of(rows, "llm_calls") == {0: 4.0, 1: 1.0, 2: 1.0}
    assert rows_of(rows, "llm_calls_per_adult") == {0: 2.0, 1: 0.25, 2: 0.0}


@pytest.mark.req("REQ-LLM-010")
def test_metrics_report_calls_per_kind() -> None:
    """AC2: llm_calls.<kind> rows give each day's calls of that kind, 0 on days without;
    embeddings are not a kind."""
    base = [Row(0, "adults", 2.0), Row(1, "adults", 4.0)]
    calls = [call(0), call(1), call(2, "reflection"), call(3, "embed"), call(11, "dialogue")]
    rows = llm_usage(base, calls, PER_DAY)
    assert rows_of(rows, "llm_calls.plan") == {0: 2.0, 1: 0.0}
    assert rows_of(rows, "llm_calls.reflection") == {0: 1.0, 1: 0.0}
    assert rows_of(rows, "llm_calls.dialogue") == {0: 0.0, 1: 1.0}
    assert not rows_of(rows, "llm_calls.embed")
    assert rows_of(rows, "llm_calls") == {0: 3.0, 1: 1.0}


def test_cached_calls_count_so_replays_report_the_same() -> None:
    """AC1: a replayed call is logged with cached=True and counts like a live one."""
    base = [Row(0, "adults", 2.0)]
    live = [call(1), call(2, "reflection"), call(3, "embed")]
    replayed = [call(1, cached=True), call(2, "reflection", cached=True), call(3, "embed")]
    assert llm_usage(base, live, PER_DAY) == llm_usage(base, replayed, PER_DAY)
    assert rows_of(llm_usage(base, replayed, PER_DAY), "llm_calls") == {0: 2.0}


def test_budget_line_flags_over_budget() -> None:
    """AC1: the report states the mean over complete days and flags exceeding the budget."""
    rows = [
        Row(0, "llm_calls_per_adult", 10.0),
        Row(1, "llm_calls_per_adult", 20.0),
        Row(2, "llm_calls_per_adult", 99.0),  # the current, unfinished day is left out
    ]
    assert budget_line(rows, 20.0) == "LLM calls per adult per day: 15.0 (budget 20)"
    assert budget_line(rows, 14.0) == "LLM calls per adult per day: 15.0 (budget 14) over budget"
    assert budget_line(rows, 15.0) == "LLM calls per adult per day: 15.0 (budget 15)"


def test_budget_line_with_no_complete_day_reports_zero() -> None:
    """AC1: before the first day finishes there is nothing to average."""
    assert budget_line([Row(0, "llm_calls_per_adult", 5.0)], 20.0).startswith(
        "LLM calls per adult per day: 0.0 "
    )
    assert budget_line([], 20.0) == "LLM calls per adult per day: 0.0 (budget 20)"


def test_metrics_parquet_has_llm_rows_for_a_model_run(tmp_path: Path) -> None:
    """AC1: a run with a model writes llm_calls and llm_calls_per_adult rows to the metrics."""
    (tmp_path / "replies.yaml").write_text(yaml.safe_dump(REPLIES), encoding="utf-8")
    path = tmp_path / "exp.yaml"
    path.write_text(yaml.safe_dump(EXPERIMENT), encoding="utf-8")
    session = start(load_experiment(path), tmp_path / "out")
    advance(session, days=1)
    log = session.gateway.calls
    assert log is not None
    expected = sum(1 for r in log.records() if r.kind != "embed")
    rows = session.run_dir.read_metrics()
    session.close()
    assert expected > 0
    assert rows_of(rows, "llm_calls")[0] == expected
    assert rows_of(rows, "llm_calls_per_adult")[0] == expected / 2


def test_default_village_stays_within_budget(tmp_path: Path) -> None:
    """AC1: with default parameters and the fake backend, a village whose model plans a long
    stretch at a time stays within the configured budget of calls per adult per day."""
    long_rest = json.dumps(
        {"goal": "rest", "steps": [{"action": "rest", "qty": 100}], "reason": "tired"}
    )
    replies = [{"kind": "plan", "replies": [long_rest]}, REPLIES[1]]
    (tmp_path / "replies.yaml").write_text(yaml.safe_dump(replies), encoding="utf-8")
    path = tmp_path / "exp.yaml"
    path.write_text(yaml.safe_dump(EXPERIMENT), encoding="utf-8")
    session = start(load_experiment(path), tmp_path / "out")
    advance(session, days=1)
    rows = session.run_dir.read_metrics()
    session.close()
    budget = LLMConfig().budget_per_adult_day
    first_day = rows_of(rows, "llm_calls_per_adult")[0]
    assert 0 < first_day <= budget
    assert "over budget" not in budget_line(rows, budget)


def test_run_summary_ends_with_the_budget_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: `pericles run` prints the budget line after the day summary."""
    (tmp_path / "replies.yaml").write_text(yaml.safe_dump(REPLIES), encoding="utf-8")
    path = tmp_path / "exp.yaml"
    path.write_text(yaml.safe_dump(EXPERIMENT), encoding="utf-8")
    assert main(["run", str(path), "--out", str(tmp_path / "out"), "--days", "2"]) == 0
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert last.startswith("LLM calls per adult per day: ")
    assert last.endswith("(budget 20)") or last.endswith("over budget")
