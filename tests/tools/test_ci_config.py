import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def run_commands(workflow: str) -> str:
    data: dict[str, Any] = yaml.safe_load((ROOT / workflow).read_text(encoding="utf-8"))
    commands = [step.get("run", "") for job in data["jobs"].values() for step in job["steps"]]
    return "\n".join(commands)


@pytest.mark.req("REQ-NFR-005")
def test_ci_runs_every_quality_gate() -> None:
    """AC1: ruff, mypy --strict, pytest, traceability and viewer gates all run in CI."""
    commands = run_commands(".github/workflows/ci.yml")
    for gate in (
        "uv sync --locked",
        "ruff check",
        "ruff format --check",
        "mypy",
        "pytest",
        "pericles_tools.traceability check",
        "pericles_tools.adr check",
        "pnpm install --frozen-lockfile",
        "pnpm lint",
        "pnpm typecheck",
        "pnpm test",
        "pnpm build",
    ):
        assert gate in commands, gate


@pytest.mark.req("REQ-NFR-006")
def test_mutation_runs_incrementally_on_prs_and_fully_nightly() -> None:
    """AC2: changed modules on PRs; full run nightly (Python and viewer)."""
    assert "mutation_gate run --changed-since" in run_commands(".github/workflows/ci.yml")
    nightly = run_commands(".github/workflows/mutation-nightly.yml")
    assert "mutation_gate run" in nightly
    assert "--changed-since" not in nightly
    assert "pnpm mutation" in nightly


CAP_KIB = 3 * 1024 * 1024  # 3 GiB: the clean run in mutmut's own process needs more than 2


def test_mutation_runs_cap_memory_per_process() -> None:
    """Both mutation runs cap each process's memory, so a runaway mutant fails instead of
    taking the runner down."""
    for workflow in (".github/workflows/ci.yml", ".github/workflows/mutation-nightly.yml"):
        commands = run_commands(workflow)
        assert f"ulimit -d {CAP_KIB}\n" in commands
        assert commands.index("ulimit -d") < commands.index("mutation_gate run")


@pytest.mark.req("REQ-NFR-006")
def test_mutation_is_sharded_and_judged_over_all_shards() -> None:
    """AC2: each workflow runs mutation in shards that fit GitHub's 6-hour job limit, and a
    final step judges the thresholds over every shard's results together."""
    for workflow in (".github/workflows/ci.yml", ".github/workflows/mutation-nightly.yml"):
        data: dict[str, Any] = yaml.safe_load((ROOT / workflow).read_text(encoding="utf-8"))
        commands = run_commands(workflow)
        assert "--shard ${{ matrix.shard }}/" in commands
        assert "--results-out" in commands
        assert "mutation_gate check" in commands
        jobs = data["jobs"].values()
        sharded = [job for job in jobs if "shard" in job.get("strategy", {}).get("matrix", {})]
        assert len(sharded) == 1
        assert sharded[0]["timeout-minutes"] < 360
        assert sharded[0]["strategy"]["fail-fast"] is False


def shard_count(workflow: str) -> int:
    """How many mutation shards `workflow` runs; they must be exactly 1..N of the command's /N."""
    data: dict[str, Any] = yaml.safe_load((ROOT / workflow).read_text(encoding="utf-8"))
    [shards] = [
        job["strategy"]["matrix"]["shard"]
        for job in data["jobs"].values()
        if "shard" in job.get("strategy", {}).get("matrix", {})
    ]
    [count] = re.findall(r"--shard \$\{\{ matrix\.shard \}\}/(\d+)", run_commands(workflow))
    assert shards == list(range(1, int(count) + 1)), workflow
    return len(shards)


@pytest.mark.req("REQ-NFR-006")
def test_mutation_shards_cover_every_module_and_the_full_run_has_at_least_as_many() -> None:
    """AC2: the shard list matches the /N each shard is given, so no module is skipped, and the
    nightly full run, which mutates more than any PR, has no fewer shards than the PR run."""
    pr = shard_count(".github/workflows/ci.yml")
    nightly = shard_count(".github/workflows/mutation-nightly.yml")
    assert nightly >= pr
