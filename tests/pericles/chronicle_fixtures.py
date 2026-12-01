"""Helpers that build small, faithful run directories for the chronicle tests.

Not a test module: later chronicle tests import `make_run` and `villager_snapshot`.
"""

import json
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

from pericles.experiment.eventlog import SCHEMA

SNAPSHOT_NAME = "snapshots/tick-{tick:010d}.json"


def villager_snapshot(
    tick: int,
    villagers: list[dict[str, Any]],
    social: dict[str, Any] | None = None,
    width: int = 4,
    height: int = 4,
) -> dict[str, Any]:
    """A minimal snapshot: `world.tilemap` and `world.villagers`, plus `agents.social`."""
    return {
        "world": {
            "tick": tick,
            "tilemap": {"width": width, "height": height, "terrain": ["grass"] * (width * height)},
            "villagers": villagers,
        },
        "agents": {"social": social if social is not None else {}},
    }


def make_run(
    tmp_path: Path,
    events: Sequence[tuple[int, str, dict[str, Any]]],
    snapshots: Mapping[int, dict[str, Any]] | None = None,
    config: dict[str, Any] | None = None,
) -> Path:
    """Write a run directory under `tmp_path`; `seq` is numbered per tick in list order."""
    run = tmp_path / "run"
    (run / "snapshots").mkdir(parents=True)
    conn = sqlite3.connect(run / "events.sqlite")
    conn.executescript(SCHEMA)
    seqs: dict[int, int] = {}
    for tick, kind, data in events:
        seq = seqs.get(tick, 0)
        seqs[tick] = seq + 1
        conn.execute(
            "INSERT INTO events (tick, seq, kind, data) VALUES (?, ?, ?, ?)",
            (tick, seq, kind, json.dumps(data, sort_keys=True)),
        )
        conn.execute("INSERT OR IGNORE INTO ticks (tick) VALUES (?)", (tick,))
    conn.commit()
    conn.close()
    for tick, snapshot in (snapshots or {}).items():
        (run / SNAPSHOT_NAME.format(tick=tick)).write_text(json.dumps(snapshot))
    (run / "config.yaml").write_text(yaml.safe_dump(config or {}))
    (run / "meta.json").write_text(json.dumps({"schema_version": 3, "seed": 1}))
    return run
