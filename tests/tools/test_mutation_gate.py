import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from pericles_tools.mutation_gate import (
    THRESHOLDS,
    Score,
    failures,
    has_mutable_code,
    main,
    module_globs,
    package_of,
    parse_results,
    scores,
)

pytestmark = pytest.mark.req("REQ-NFR-006")

RESULTS = """
    pericles.core.world.x_step__mutmut_1: killed
    pericles.core.world.xǁWorldǁtick__mutmut_2: survived
    pericles.core.world.x_step__mutmut_3: timeout
    pericles.core.world.x_step__mutmut_4: not checked
    pericles.llm.gateway.x_call__mutmut_1: no tests
    pericles.llm.gateway.x_call__mutmut_2: killed
    pericles.experiment.run.x_go__mutmut_1: survived
"""


def test_thresholds_match_the_requirement() -> None:
    """AC2: core ≥ 80%, agents and llm ≥ 70%."""
    assert THRESHOLDS == {
        "pericles.core": 0.80,
        "pericles.agents": 0.70,
        "pericles.llm": 0.70,
        "pericles.analysis": 0.70,
    }


def test_parse_results_and_package_of() -> None:
    results = parse_results(RESULTS)
    assert results["pericles.core.world.xǁWorldǁtick__mutmut_2"] == "survived"
    assert results["pericles.llm.gateway.x_call__mutmut_1"] == "no tests"
    assert package_of("pericles.core.world.xǁWorldǁtick__mutmut_2") == "pericles.core"


def test_scores_count_statuses_and_ignore_unchecked() -> None:
    result = scores(parse_results(RESULTS), THRESHOLDS)
    assert result["pericles.core"] == Score(killed=2, survived=1)
    assert result["pericles.llm"] == Score(killed=1, survived=1)
    assert result["pericles.agents"] == Score(killed=0, survived=0)
    assert "pericles.experiment" not in result


def test_score_ratio() -> None:
    assert Score(killed=3, survived=1).ratio == 0.75
    assert Score(killed=0, survived=0).ratio == 1.0


def test_failures_only_for_packages_below_threshold_with_mutants() -> None:
    result = {
        "pericles.core": Score(killed=79, survived=21),
        "pericles.llm": Score(killed=7, survived=3),
        "pericles.agents": Score(killed=0, survived=0),
    }
    messages = failures(result, THRESHOLDS)
    assert len(messages) == 1
    assert "pericles.core" in messages[0] and "79.0%" in messages[0]


def test_exact_threshold_passes() -> None:
    assert failures({"pericles.core": Score(killed=80, survived=20)}, THRESHOLDS) == []


def test_module_globs_from_changed_files() -> None:
    changed = [
        "src/pericles/core/world.py",
        "src/pericles/agents/__init__.py",
        "src/pericles/experiment/run.py",
        "tests/pericles/test_world.py",
        "src/pericles/core/content.yaml",
    ]
    assert module_globs(changed) == ["pericles.core.world.*", "pericles.agents.x*"]


def test_has_mutable_code(tmp_path: Path) -> None:
    empty = tmp_path / "a.py"
    empty.write_text('"""Docstring only."""\n__version__ = "1"\n', encoding="utf-8")
    code = tmp_path / "b.py"
    code.write_text("def f() -> int:\n    return 1\n", encoding="utf-8")
    assert has_mutable_code([empty]) is False
    assert has_mutable_code([empty, code]) is True


class FakeRunner:
    def __init__(
        self, results: str, run_code: int = 0, diff: str = "", run_out: str = "", run_err: str = ""
    ) -> None:
        self.results, self.run_code, self.diff = results, run_code, diff
        self.run_out, self.run_err = run_out, run_err
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        if args[:2] == ["git", "diff"]:
            return subprocess.CompletedProcess(list(args), 0, self.diff, "")
        if args[:2] == ["mutmut", "run"]:
            out, err = self.run_out, self.run_err
            return subprocess.CompletedProcess(list(args), self.run_code, out, err)
        return subprocess.CompletedProcess(list(args), 0, self.results, "")


def make_src(root: Path, with_code: bool) -> None:
    pkg = root / "src/pericles/core"
    pkg.mkdir(parents=True)
    body = "def f() -> int:\n    return 1\n" if with_code else '"""Empty."""\n'
    (pkg / "world.py").write_text(body, encoding="utf-8")


def test_main_skips_when_nothing_to_mutate(tmp_path: Path) -> None:
    make_src(tmp_path, with_code=False)
    runner = FakeRunner(results="")
    assert main(["run"], runner=runner, root=tmp_path) == 0
    assert not any(call[0] == "mutmut" for call in runner.calls)


def test_main_fails_when_mutmut_produces_no_results_for_real_code(tmp_path: Path) -> None:
    make_src(tmp_path, with_code=True)
    assert main(["run"], runner=FakeRunner(results="", run_code=1), root=tmp_path) == 1


def test_main_fails_below_threshold_and_passes_above(tmp_path: Path) -> None:
    make_src(tmp_path, with_code=True)
    low = "    pericles.core.world.x_f__mutmut_1: survived\n"
    high = "    pericles.core.world.x_f__mutmut_1: killed\n"
    assert main(["run"], runner=FakeRunner(results=low), root=tmp_path) == 1
    assert main(["run"], runner=FakeRunner(results=high), root=tmp_path) == 0


def test_main_changed_since_runs_only_changed_modules(tmp_path: Path) -> None:
    make_src(tmp_path, with_code=True)
    runner = FakeRunner(
        results="    pericles.core.world.x_f__mutmut_1: killed\n",
        diff="src/pericles/core/world.py\nREADME.md\n",
    )
    assert main(["run", "--changed-since", "origin/main"], runner=runner, root=tmp_path) == 0
    assert ["git", "diff", "--name-only", "origin/main...HEAD"] in runner.calls
    assert ["mutmut", "run", "pericles.core.world.*"] in runner.calls


def test_changed_files_excluded_from_mutation_are_skipped(tmp_path: Path) -> None:
    """A change only to a file in [tool.mutmut] do_not_mutate has nothing to mutate: the gate
    passes without asking mutmut, which fails when its filter matches no mutant."""
    make_src(tmp_path, with_code=True)
    (tmp_path / "pyproject.toml").write_text(
        '[tool.mutmut]\ndo_not_mutate = ["src/pericles/core/world.py"]\n', encoding="utf-8"
    )
    runner = FakeRunner(results="", run_code=1, diff="src/pericles/core/world.py\n")
    assert main(["run", "--changed-since", "origin/main"], runner=runner, root=tmp_path) == 0
    assert not any(call[0] == "mutmut" for call in runner.calls)


def test_main_changed_since_with_no_relevant_changes_passes(tmp_path: Path) -> None:
    make_src(tmp_path, with_code=True)
    runner = FakeRunner(results="", diff="README.md\n")
    assert main(["run", "--changed-since", "origin/main"], runner=runner, root=tmp_path) == 0
    assert not any(call[0] == "mutmut" for call in runner.calls)


def test_changed_out_of_scope_files_do_not_count_as_mutable(tmp_path: Path) -> None:
    pkg = tmp_path / "src/pericles/core"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text('"""Docstring."""\n', encoding="utf-8")
    server = tmp_path / "src/pericles/server"
    server.mkdir(parents=True)
    (server / "app.py").write_text("def serve() -> None:\n    pass\n", encoding="utf-8")
    runner = FakeRunner(
        results="", run_code=1, diff="src/pericles/core/__init__.py\nsrc/pericles/server/app.py\n"
    )
    assert main(["run", "--changed-since", "origin/main"], runner=runner, root=tmp_path) == 0
    assert not any(call[0] == "mutmut" for call in runner.calls)


NO_TESTS_FOUND = "Stopping early, because we could not find any test case for any mutant."


class OutputRunner(FakeRunner):
    def __init__(self, results: str, run_code: int, run_out: str) -> None:
        super().__init__(results=results, run_code=run_code)
        self.run_out = run_out

    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if list(args[:2]) == ["mutmut", "run"]:
            self.calls.append(list(args))
            return subprocess.CompletedProcess(list(args), self.run_code, self.run_out, "")
        return super().__call__(args)


def test_zero_mutants_generated_passes(tmp_path: Path) -> None:
    """Functions mutmut does not mutate (Protocol stubs, decorated) yield no mutants."""
    make_src(tmp_path, with_code=True)
    runner = OutputRunner(results="", run_code=1, run_out=NO_TESTS_FOUND)
    assert main(["run"], runner=runner, root=tmp_path) == 0


def test_mutmut_crash_without_results_fails(tmp_path: Path) -> None:
    make_src(tmp_path, with_code=True)
    runner = OutputRunner(results="", run_code=2, run_out="Traceback (most recent call last):")
    assert main(["run"], runner=runner, root=tmp_path) == 1


def test_unchecked_in_scope_mutants_fail(tmp_path: Path) -> None:
    """A partial run (crash or interrupt) must not report a perfect score."""
    make_src(tmp_path, with_code=True)
    results = (
        "    pericles.core.world.x_f__mutmut_1: killed\n"
        "    pericles.core.world.x_f__mutmut_2: not checked\n"
    )
    assert main(["run"], runner=FakeRunner(results=results, run_code=1), root=tmp_path) == 1


def test_unchecked_mutants_show_mutmut_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """When mutants go unchecked, the gate prints the tail of mutmut's output so CI shows why."""
    make_src(tmp_path, with_code=True)
    results = "    pericles.core.world.x_f__mutmut_1: not checked\n"
    runner = FakeRunner(results=results, run_code=1, run_out="clean run failed", run_err="E boom")
    assert main(["run"], runner=runner, root=tmp_path) == 1
    out = capsys.readouterr().out
    assert "clean run failed" in out and "E boom" in out


def test_unchecked_mutants_outside_changed_modules_are_ignored(tmp_path: Path) -> None:
    make_src(tmp_path, with_code=True)
    results = (
        "    pericles.core.world.x_f__mutmut_1: killed\n"
        "    pericles.core.other.x_g__mutmut_1: not checked\n"
    )
    runner = FakeRunner(results=results, diff="src/pericles/core/world.py\n")
    assert main(["run", "--changed-since", "origin/main"], runner=runner, root=tmp_path) == 0


class FailingDiff(FakeRunner):
    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if list(args[:2]) == ["git", "diff"]:
            return subprocess.CompletedProcess(list(args), 128, "", "fatal: bad revision")
        return super().__call__(args)


def test_git_diff_failure_fails_the_gate(tmp_path: Path) -> None:
    make_src(tmp_path, with_code=True)
    runner = FailingDiff(results="")
    assert main(["run", "--changed-since", "origin/nope"], runner=runner, root=tmp_path) == 1


def test_max_children_is_passed_to_mutmut(tmp_path: Path) -> None:
    """CI can cap mutmut's parallel workers so the run fits the runner's memory."""
    make_src(tmp_path, with_code=True)
    runner = FakeRunner(results="    pericles.core.world.x_f__mutmut_1: killed\n")
    assert main(["run", "--max-children", "2"], runner=runner, root=tmp_path) == 0
    assert ["mutmut", "run", "--max-children", "2"] in runner.calls


def test_without_max_children_mutmut_picks_its_own(tmp_path: Path) -> None:
    """With no cap, mutmut runs with its default worker count."""
    make_src(tmp_path, with_code=True)
    runner = FakeRunner(results="    pericles.core.world.x_f__mutmut_1: killed\n")
    assert main(["run"], runner=runner, root=tmp_path) == 0
    assert ["mutmut", "run"] in runner.calls
