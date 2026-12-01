"""Load a finished (or running) run directory into a `RunRecord` (REQ-EXP-009, ADR-0022).

Read-only and tolerant: only a directory without `events.sqlite` is refused.
Missing files and fields give defaults; unparseable snapshots are skipped.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from pericles.core.events import Event

DEFAULT_TICK_MINUTES = 1
DEFAULT_DAY_MINUTES = 1440
SQLITE_TIMEOUT_S = 5.0
MINUTES_PER_HOUR = 60
EVENTS_FILE = "events.sqlite"
CONFIG_FILE = "config.yaml"
META_FILE = "meta.json"
SNAPSHOT_DIR = "snapshots"
SNAPSHOT_GLOB = "tick-*.json"


class ChronicleError(Exception):
    """The directory is not a run the chronicle can read."""


@dataclass(frozen=True)
class Calendar:
    tick_minutes: int = DEFAULT_TICK_MINUTES
    ticks_per_day: int = DEFAULT_DAY_MINUTES // DEFAULT_TICK_MINUTES

    def day(self, tick: int) -> int:
        """0-based day of a tick."""
        return tick // self.ticks_per_day

    def clock(self, tick: int) -> str:
        """`HH:MM` of a tick within its day."""
        minute = (tick % self.ticks_per_day) * self.tick_minutes
        return f"{minute // MINUTES_PER_HOUR:02d}:{minute % MINUTES_PER_HOUR:02d}"


@dataclass(frozen=True)
class Terrain:
    width: int
    height: int
    cells: tuple[str, ...]  # row-major terrain names


@dataclass(frozen=True)
class RunRecord:
    name: str
    events: tuple[Event, ...]
    snapshots: Mapping[int, Mapping[str, Any]]  # tick -> parsed snapshot, sorted by tick
    calendar: Calendar
    names: Mapping[str, str] = field(default_factory=dict)  # villager id -> name
    models: Mapping[str, str] = field(default_factory=dict)  # alias -> backend model name
    seed: int | None = None
    terrain: Terrain | None = None

    def name_of(self, vid: str) -> str:
        return self.names.get(vid, vid)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _positive_int(value: Any, default: int) -> int:
    return (
        value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else default
    )


def _event_data(raw: Any) -> Mapping[str, Any]:
    try:
        return _mapping(json.loads(raw))
    except (TypeError, ValueError):
        return {}


def _read_events(path: Path) -> tuple[Event, ...]:
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=SQLITE_TIMEOUT_S)
        try:
            rows = conn.execute(
                "SELECT tick, seq, kind, data FROM events ORDER BY tick, seq"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as error:
        raise ChronicleError(f"{path} cannot be read as an event log ({error})") from error
    return tuple(Event(int(t), int(s), str(k), _event_data(d)) for t, s, k, d in rows)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _read_config(run_dir: Path) -> Mapping[str, Any]:
    try:
        return _mapping(yaml.safe_load((run_dir / CONFIG_FILE).read_text()))
    except (OSError, yaml.YAMLError):
        return {}


def _calendar(config: Mapping[str, Any]) -> Calendar:
    engine = _mapping(config.get("engine"))
    cal = _mapping(engine.get("calendar"))
    # Saved configs keep tick_minutes inside the calendar; accept it on the engine too.
    tick_minutes = _positive_int(
        cal.get("tick_minutes", engine.get("tick_minutes")), DEFAULT_TICK_MINUTES
    )
    day_minutes = _positive_int(cal.get("day_minutes"), DEFAULT_DAY_MINUTES)
    return Calendar(tick_minutes, max(1, day_minutes // tick_minutes))


def _models(config: Mapping[str, Any]) -> dict[str, str]:
    models = _mapping(_mapping(config.get("llm")).get("models"))
    return {
        str(alias): str(spec["name"])
        for alias, spec in sorted(models.items())
        if isinstance(spec, Mapping) and "name" in spec
    }


def _read_snapshots(run_dir: Path) -> dict[int, Mapping[str, Any]]:
    snapshots: dict[int, Mapping[str, Any]] = {}
    for path in sorted((run_dir / SNAPSHOT_DIR).glob(SNAPSHOT_GLOB)):
        data = _read_json(path)
        try:
            tick = int(path.stem.removeprefix("tick-"))
        except ValueError:
            continue
        if isinstance(data, Mapping):
            snapshots[tick] = data
    return dict(sorted(snapshots.items()))


def _names(snapshots: Mapping[int, Mapping[str, Any]]) -> dict[str, str]:
    names: dict[str, str] = {}
    for snapshot in snapshots.values():
        villagers = _mapping(snapshot.get("world")).get("villagers")
        if not isinstance(villagers, list):
            continue
        for villager in villagers:
            if isinstance(villager, Mapping) and "id" in villager and "name" in villager:
                names[str(villager["id"])] = str(villager["name"])
    return names


def _terrain(snapshots: Mapping[int, Mapping[str, Any]]) -> Terrain | None:
    for snapshot in snapshots.values():
        tilemap = _mapping(_mapping(snapshot.get("world")).get("tilemap"))
        width, height, cells = tilemap.get("width"), tilemap.get("height"), tilemap.get("terrain")
        if isinstance(width, int) and isinstance(height, int) and isinstance(cells, list):
            return Terrain(width, height, tuple(str(c) for c in cells))
        return None  # only the first snapshot defines the terrain
    return None


def load_run(run_dir: Path) -> RunRecord:
    events_path = run_dir / EVENTS_FILE
    if not events_path.exists():
        raise ChronicleError(f"{run_dir} is not a run directory: no {EVENTS_FILE}")
    config = _read_config(run_dir)
    snapshots = _read_snapshots(run_dir)
    seed = _mapping(_read_json(run_dir / META_FILE)).get("seed")
    return RunRecord(
        name=run_dir.name,
        events=_read_events(events_path),
        snapshots=snapshots,
        calendar=_calendar(config),
        names=_names(snapshots),
        models=_models(config),
        seed=seed if isinstance(seed, int) else None,
        terrain=_terrain(snapshots),
    )
