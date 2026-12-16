"""Run mutmut and enforce per-package mutation-score thresholds (REQ-NFR-006, ADR-0008)."""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

THRESHOLDS: dict[str, float] = {
    "pericles.core": 0.80,
    "pericles.agents": 0.70,
    "pericles.llm": 0.70,
    "pericles.analysis": 0.70,
}
KILLED = frozenset({"killed", "timeout", "segfault"})
SURVIVED = frozenset({"survived", "no tests", "suspicious"})
NO_TESTS_FOUND = "could not find any test case for any mutant"
RESULT_LINE = re.compile(r"^\s*(\S+__mutmut_\d+): (.+?)\s*$")

Runner = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]

# The child of `probe`: makes mutants for one file in a scratch copy of the project layout and
# prints its peak resident memory in MiB (macOS reports bytes, Linux KiB). This is the part of
# `mutmut run` that needs the most memory (the M3d CI fix), so it is measured alone.
PROBE_PREFIX = "peak_mib="
PROBE_CHILD = f"""
import os, resource, shutil, sys, tempfile
from pathlib import Path
root, rel = Path(sys.argv[1]).resolve(), sys.argv[2]
with tempfile.TemporaryDirectory() as scratch:
    work = Path(scratch)
    shutil.copy(root / "pyproject.toml", work / "pyproject.toml")
    (work / rel).parent.mkdir(parents=True)
    shutil.copy(root / rel, work / rel)
    (work / "mutants" / rel).parent.mkdir(parents=True)
    os.chdir(work)
    from mutmut.__main__ import create_mutants_for_file
    create_mutants_for_file(Path(rel), Path("mutants") / rel)
peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
print("{PROBE_PREFIX}" + str(peak / (1048576 if sys.platform == "darwin" else 1024)))
"""


@dataclass(frozen=True)
class Score:
    killed: int
    survived: int

    @property
    def total(self) -> int:
        return self.killed + self.survived

    @property
    def ratio(self) -> float:
        return 1.0 if self.total == 0 else self.killed / self.total


def parse_results(text: str) -> dict[str, str]:
    results: dict[str, str] = {}
    for line in text.splitlines():
        match = RESULT_LINE.match(line)
        if match is not None:
            results[match.group(1)] = match.group(2)
    return results


def package_of(mutant: str) -> str:
    return ".".join(mutant.split(".")[:2])


def scores(results: Mapping[str, str], packages: Iterable[str]) -> dict[str, Score]:
    counts = {pkg: [0, 0] for pkg in packages}
    for mutant, status in results.items():
        pkg = package_of(mutant)
        if pkg not in counts:
            continue
        if status in KILLED:
            counts[pkg][0] += 1
        elif status in SURVIVED:
            counts[pkg][1] += 1
    return {pkg: Score(killed=k, survived=s) for pkg, (k, s) in counts.items()}


def failures(result: Mapping[str, Score], thresholds: Mapping[str, float]) -> list[str]:
    messages: list[str] = []
    for pkg in sorted(result):
        score = result[pkg]
        if score.total and score.ratio < thresholds[pkg]:
            messages.append(
                f"{pkg}: mutation score {score.ratio:.1%} below {thresholds[pkg]:.0%} "
                f"({score.killed} killed, {score.survived} survived)"
            )
    return messages


def module_globs(changed_files: Iterable[str]) -> list[str]:
    globs: list[str] = []
    for name in changed_files:
        if not (name.startswith("src/pericles/") and name.endswith(".py")):
            continue
        module = name.removeprefix("src/").removesuffix(".py").replace("/", ".")
        if package_of(module) not in THRESHOLDS:
            continue
        if module.endswith(".__init__"):
            globs.append(module.removesuffix(".__init__") + ".x*")
        else:
            globs.append(module + ".*")
    return globs


def shard(globs: Iterable[str], spec: str) -> list[str]:
    """Shard `I/N` (1-based) of `globs`: every Nth glob in sorted order, starting at the Ith."""
    parts = spec.split("/")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        raise ValueError(f"shard must look like I/N, got {spec!r}")
    index, count = int(parts[0]), int(parts[1])
    if not 1 <= index <= count:
        raise ValueError(f"shard {spec!r}: need 1 <= I <= N")
    return [g for k, g in enumerate(sorted(globs)) if k % count == index - 1]


def _module_of(path: str) -> str:
    """`src/pericles/core/__init__.py` -> `pericles.core`; other files map to their module."""
    module = path.removeprefix("src/").removesuffix(".py").replace("/", ".")
    return module.removesuffix(".__init__")


def _module_of_glob(glob: str) -> str:
    return glob.removesuffix(".x*") if glob.endswith(".x*") else glob.removesuffix(".*")


def has_mutable_code(files: Iterable[Path]) -> bool:
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) for n in ast.walk(tree)):
            return True
    return False


def _is_mutation_tested(name: str) -> bool:
    if not (name.startswith("src/pericles/") and name.endswith(".py")):
        return False
    module = name.removeprefix("src/").removesuffix(".py").replace("/", ".")
    return package_of(module) in THRESHOLDS


def _run(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(args), capture_output=True, text=True, check=False)


def excluded_files(root: Path) -> frozenset[str]:
    """Paths in pyproject's [tool.mutmut] do_not_mutate; mutmut makes no mutants for them."""
    path = root / "pyproject.toml"
    if not path.exists():
        return frozenset()
    config = tomllib.loads(path.read_text(encoding="utf-8"))
    return frozenset(config.get("tool", {}).get("mutmut", {}).get("do_not_mutate", []))


def _package_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for pkg in THRESHOLDS:
        files += sorted((root / "src" / Path(*pkg.split("."))).rglob("*.py"))
    return files


def probe_peak_mib(path: str, runner: Runner, root: Path) -> float:
    """Peak memory (MiB) of mutmut's mutant generation for the file `path` (relative to root)."""
    done = runner([sys.executable, "-c", PROBE_CHILD, str(root), path])
    for line in done.stdout.splitlines():
        if line.startswith(PROBE_PREFIX):
            return float(line.removeprefix(PROBE_PREFIX))
    raise ValueError(f"probe of {path} failed (exit {done.returncode}): {done.stderr[-500:]}")


def main(argv: Sequence[str] | None = None, runner: Runner = _run, root: Path = Path(".")) -> int:
    parser = argparse.ArgumentParser(prog="pericles_tools.mutation_gate")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--changed-since", default=None, help="git ref; mutate only changed modules")
    run.add_argument("--max-children", type=int, default=None, help="cap mutmut's parallel workers")
    run.add_argument("--shard", default=None, help="I/N: mutate only this share of the modules")
    run.add_argument(
        "--results-out", default=None, help="write the results here; `check` judges the scores"
    )
    check = sub.add_parser("check", help="judge the scores of the results files of all shards")
    check.add_argument("files", nargs="+")
    probe = sub.add_parser("probe", help="peak memory of mutant generation for one file")
    probe.add_argument("file", help="a source file, relative to the project root")
    args = parser.parse_args(argv)
    if args.command == "probe":
        try:
            print(f"{args.file}: {probe_peak_mib(args.file, runner, root):.0f} MiB")
        except ValueError as error:
            print(f"mutation gate: {error}")
            return 1
        return 0
    if args.command == "check":
        return _check(args.files)
    try:
        return _gate(args, runner, root)
    except ValueError as error:
        print(f"mutation gate: {error}")
        return 1


def _report(in_scope: Mapping[str, str]) -> int:
    result = scores(in_scope, THRESHOLDS)
    for pkg in sorted(result):
        score = result[pkg]
        if score.total:
            need = THRESHOLDS[pkg]
            print(f"{pkg}: {score.ratio:.1%} ({score.killed}/{score.total}), need {need:.0%}")
    messages = failures(result, THRESHOLDS)
    for message in messages:
        print(f"error: {message}")
    return 1 if messages else 0


def _check(files: Sequence[str]) -> int:
    combined: dict[str, str] = {}
    for name in files:
        path = Path(name)
        if not path.exists():
            print(f"mutation gate: results file {name} is missing")
            return 1
        combined.update(parse_results(path.read_text(encoding="utf-8")))
    return _report(combined)


def _write(path: str | None, in_scope: Mapping[str, str]) -> None:
    if path is not None:
        lines = [f"{name}: {in_scope[name]}\n" for name in sorted(in_scope)]
        Path(path).write_text("".join(lines), encoding="utf-8")


def _gate(args: argparse.Namespace, runner: Runner, root: Path) -> int:

    globs: list[str] = []
    targets = _package_files(root)
    if args.changed_since is not None:
        diff = runner(["git", "diff", "--name-only", f"{args.changed_since}...HEAD"])
        if diff.returncode != 0:
            print(f"mutation gate: git diff against {args.changed_since} failed: {diff.stderr}")
            return 1
        excluded = excluded_files(root)
        changed = [name for name in diff.stdout.split() if name not in excluded]
        globs = module_globs(changed)
        if not globs:
            print("mutation gate: no mutation-tested modules changed")
            _write(args.results_out, {})
            return 0
        targets = [root / n for n in changed if _is_mutation_tested(n)]
    if args.shard is not None:
        if not globs:
            excluded = excluded_files(root)
            names = [p.relative_to(root).as_posix() for p in targets]
            globs = module_globs(n for n in names if n not in excluded)
        globs = shard(globs, args.shard)
        if not globs:
            print(f"mutation gate: shard {args.shard} has no modules")
            _write(args.results_out, {})
            return 0
        modules = {_module_of_glob(g) for g in globs}
        targets = [p for p in targets if _module_of(p.relative_to(root).as_posix()) in modules]
    if not has_mutable_code(p for p in targets if p.exists()):
        print("mutation gate: no functions to mutate yet")
        _write(args.results_out, {})
        return 0

    workers = [] if args.max_children is None else ["--max-children", str(args.max_children)]
    run_proc = runner(["mutmut", "run", *workers, *globs])
    results = parse_results(runner(["mutmut", "results", "--all", "true"]).stdout)
    in_scope = {
        name: status
        for name, status in results.items()
        if package_of(name) in THRESHOLDS
        and (not globs or any(fnmatchcase(name, glob) for glob in globs))
    }
    if not in_scope:
        if run_proc.returncode == 0 or NO_TESTS_FOUND in run_proc.stdout:
            print("mutation gate: mutmut generated no mutants for the selected code")
            _write(args.results_out, {})
            return 0
        print(f"mutation gate: mutmut produced no results (exit {run_proc.returncode})")
        print(run_proc.stdout[-2000:], run_proc.stderr[-2000:])
        return 1
    unchecked = sorted(n for n, st in in_scope.items() if st not in KILLED | SURVIVED)
    if unchecked:
        print(f"mutation gate: {len(unchecked)} mutant(s) not checked (exit {run_proc.returncode})")
        print("\n".join(f"  {n}: {in_scope[n]}" for n in unchecked[:20]))
        print(run_proc.stdout[-2000:], run_proc.stderr[-2000:])
        return 1
    if args.results_out is not None:
        _write(args.results_out, in_scope)
        print(f"mutation gate: {len(in_scope)} result(s) written to {args.results_out}")
        return 0
    return _report(in_scope)


if __name__ == "__main__":
    raise SystemExit(main())
