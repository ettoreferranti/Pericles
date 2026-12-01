"""`pericles run`, `pericles resume` and `pericles chronicle` (REQ-EXP-003, REQ-EXP-009)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from pericles.analysis.chronicle import ChronicleError, write_chronicle
from pericles.analysis.metrics import budget_line
from pericles.experiment.config import ExperimentError, load_experiment
from pericles.experiment.launch import advance, reopen, start
from pericles.experiment.rundir import RunDirectoryError
from pericles.llm.backend import LLMSetupError
from pericles.llm.cache import CacheMiss
from pericles.llm.gateway import BackendUnavailable

EXIT_ERROR = 2
EXIT_BACKEND = 3


def _days(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pericles", description="Run Pericles villages.")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="start a run from an experiment file")
    run.add_argument("experiment", type=Path)
    run.add_argument("--out", type=Path, required=True, help="a new, empty run directory")
    run.add_argument("--days", type=_days, help="total in-game days (default: run.days)")
    again = sub.add_parser("resume", help="continue a run from its last usable snapshot")
    again.add_argument("run_dir", type=Path)
    again.add_argument("--days", type=_days, help="total in-game days (default: run.days)")
    story = sub.add_parser("chronicle", help="write a self-contained HTML story of a run")
    story.add_argument("run_dir", type=Path)
    story.add_argument("--out", type=Path, help="output file (default: <run_dir>/chronicle.html)")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "chronicle":
        try:
            print(write_chronicle(args.run_dir, args.out))
        except (ChronicleError, OSError) as error:  # OSError: e.g. --out in a missing directory
            print(f"pericles: {error}", file=sys.stderr)
            return EXIT_ERROR
        return 0
    try:
        if args.command == "run":
            session = start(load_experiment(args.experiment), args.out)
        else:
            session = reopen(args.run_dir)
    except (ExperimentError, RunDirectoryError, LLMSetupError) as error:
        print(f"pericles: {error}", file=sys.stderr)
        return EXIT_ERROR
    try:
        for path in session.run_dir.skipped:
            print(f"pericles: skipped unusable snapshot {path}", file=sys.stderr)
        state = advance(session, args.days)
    except BackendUnavailable as error:
        print(f"pericles: {error}", file=sys.stderr)
        print(
            f"pericles: the run stopped cleanly; continue it with "
            f"`pericles resume {session.run_dir.path}`",
            file=sys.stderr,
        )
        return EXIT_BACKEND
    except CacheMiss as error:
        print(f"pericles: {error}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        session.close()
    per_day = session.experiment.engine.calendar.ticks_per_day
    if state.villagers:
        print(f"Day {state.tick // per_day}: {len(state.villagers)} villagers.")
    else:  # the last villager died during the tick before the current one
        print(f"The village died out on day {(state.tick - 1) // per_day}.")
    print(budget_line(session.run_dir.read_metrics(), session.experiment.llm.budget_per_adult_day))
    return 0
