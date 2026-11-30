"""The run chronicle: a self-contained HTML story of a finished run (REQ-EXP-009, ADR-0022)."""

from __future__ import annotations

from pathlib import Path

from pericles.analysis.chronicle.load import ChronicleError, load_run
from pericles.analysis.chronicle.portray import portray
from pericles.analysis.chronicle.render import Chronicle, render
from pericles.analysis.chronicle.story import narrate
from pericles.analysis.chronicle.trails import day_maps

CHRONICLE_FILE = "chronicle.html"
ENCODING = "utf-8"

__all__ = ["CHRONICLE_FILE", "ChronicleError", "write_chronicle"]


def write_chronicle(run_dir: Path, out: Path | None = None) -> Path:
    """Write the run's chronicle to `out` (default `run_dir/chronicle.html`) and return the path."""
    record = load_run(run_dir)
    days = narrate(
        sorted(record.events, key=lambda e: (e.tick, e.seq)), record.calendar, record.name_of
    )
    chronicle = Chronicle(
        record=record,
        days=tuple(days),
        maps=tuple(day_maps(record, days)),
        pages=tuple(portray(record, days)),
    )
    target = out if out is not None else run_dir / CHRONICLE_FILE
    target.write_text(render(chronicle), encoding=ENCODING)
    return target
