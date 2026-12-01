"""Chronicle loader (REQ-EXP-009)."""

import shutil
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from chronicle_fixtures import make_run, villager_snapshot

from pericles.analysis.chronicle.load import (
    DEFAULT_DAY_MINUTES,
    DEFAULT_TICK_MINUTES,
    ChronicleError,
    load_run,
)

CONFIG = {
    "engine": {"tick_minutes": 10, "calendar": {"day_minutes": 1440}},
    "llm": {"models": {"llama": {"name": "mistral-small3.2:24b"}}},
}


@pytest.mark.req("REQ-EXP-009")
def test_load_reads_events_in_order_and_the_calendar(tmp_path: Path) -> None:
    """AC1: events sorted by (tick, seq); the calendar comes from config.yaml."""
    run = make_run(
        tmp_path,
        [(5, "b", {"x": 1}), (2, "a", {}), (5, "c", {})],
        config=CONFIG,
    )
    record = load_run(run)
    assert [(e.tick, e.seq, e.kind) for e in record.events] == [
        (2, 0, "a"),
        (5, 0, "b"),
        (5, 1, "c"),
    ]
    assert record.events[1].data == {"x": 1}
    assert record.calendar.ticks_per_day == 144
    assert record.calendar.day(143) == 0
    assert record.calendar.day(145) == 1
    assert record.calendar.clock(150) == "01:00"
    assert record.seed == 1


@pytest.mark.req("REQ-EXP-009")
def test_load_reads_the_calendar_where_real_runs_keep_it(tmp_path: Path) -> None:
    """AC5: real config.yaml files keep tick_minutes inside engine.calendar."""
    config = {"engine": {"calendar": {"day_minutes": 1200, "tick_minutes": 5}}}
    record = load_run(make_run(tmp_path, [], config=config))
    assert record.calendar.tick_minutes == 5
    assert record.calendar.ticks_per_day == 240


@pytest.mark.req("REQ-EXP-009")
def test_load_names_models_and_terrain(tmp_path: Path) -> None:
    """AC4: names from every snapshot, models from config, terrain from the first snapshot."""
    first = villager_snapshot(0, [{"id": "ada", "name": "Ada"}], width=3, height=2)
    second = villager_snapshot(1440, [{"id": "ada", "name": "Ada"}, {"id": "bo", "name": "Bo"}])
    record = load_run(make_run(tmp_path, [(0, "a", {})], {1440: second, 0: first}, CONFIG))
    assert record.name_of("ada") == "Ada"
    assert record.name_of("bo") == "Bo"
    assert record.name_of("zz") == "zz"
    assert record.models == {"llama": "mistral-small3.2:24b"}
    assert list(record.snapshots) == [0, 1440]
    assert record.terrain is not None
    assert (record.terrain.width, record.terrain.height) == (3, 2)
    assert record.terrain.cells == ("grass",) * 6


@pytest.mark.req("REQ-EXP-009")
def test_load_skips_bad_snapshots_and_missing_files(tmp_path: Path) -> None:
    """AC5: a truncated snapshot is skipped; a bare run directory still loads."""
    run = make_run(tmp_path, [(0, "a", {})], {0: villager_snapshot(0, [])})
    (run / "snapshots" / "tick-0000000099.json").write_text('{"world": ')
    record = load_run(run)
    assert list(record.snapshots) == [0]

    bare = tmp_path / "bare"
    bare.mkdir()
    shutil.copy(run / "events.sqlite", bare / "events.sqlite")
    record = load_run(bare)
    assert record.snapshots == {}
    assert record.calendar.tick_minutes == DEFAULT_TICK_MINUTES == 1
    assert record.calendar.ticks_per_day == DEFAULT_DAY_MINUTES == 1440
    assert record.models == {}
    assert record.terrain is None
    assert record.seed is None


@pytest.mark.req("REQ-EXP-009")
def test_load_tolerates_malformed_config_and_snapshot_shapes(tmp_path: Path) -> None:
    """AC5: odd config values and snapshots without villagers or tilemap do not raise."""
    run = make_run(tmp_path, [], {0: {"world": {}}, 5: {"world": {"villagers": "x"}}})
    (run / "config.yaml").write_text("- not a mapping\n")
    (run / "meta.json").write_text("not json")
    record = load_run(run)
    assert record.names == {}
    assert record.terrain is None
    assert record.calendar.ticks_per_day == 1440


@pytest.mark.req("REQ-EXP-009")
def test_load_refuses_a_directory_without_events(tmp_path: Path) -> None:
    """AC5: only a directory without events.sqlite is refused, naming the path."""
    with pytest.raises(ChronicleError, match=str(tmp_path)):
        load_run(tmp_path)


@pytest.mark.req("REQ-EXP-009")
def test_load_opens_events_read_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """AC1: loading never writes; the connection is a mode=ro URI and leaves no siblings."""
    run = make_run(tmp_path, [(0, "a", {})])
    path = run / "events.sqlite"
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    real_connect = sqlite3.connect
    opened: list[tuple[str, bool]] = []

    def spy(database: str, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        opened.append((str(database), bool(kwargs.get("uri"))))
        connection: sqlite3.Connection = real_connect(database, *args, **kwargs)
        return connection

    monkeypatch.setattr(sqlite3, "connect", spy)
    path.chmod(0o444)
    run.chmod(0o555)
    try:
        record = load_run(run)
        siblings = sorted(p.name for p in run.iterdir())
    finally:
        run.chmod(0o755)
        path.chmod(0o644)
    assert len(record.events) == 1
    assert len(opened) == 1 and opened[0][1] is True and "mode=ro" in opened[0][0]
    assert "events.sqlite-journal" not in siblings and "events.sqlite-wal" not in siblings
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


@pytest.mark.req("REQ-EXP-009")
def test_load_refuses_an_unreadable_event_database(tmp_path: Path) -> None:
    """AC5: a zero-byte or non-sqlite events.sqlite is a ChronicleError naming the path."""
    run = make_run(tmp_path, [])
    (run / "events.sqlite").write_bytes(b"")
    with pytest.raises(ChronicleError, match=str(run)):
        load_run(run)
    (run / "events.sqlite").write_bytes(b"this is not a database" * 50)
    with pytest.raises(ChronicleError, match=str(run)):
        load_run(run)


@pytest.mark.req("REQ-EXP-009")
def test_load_keeps_events_whose_data_is_not_json(tmp_path: Path) -> None:
    """AC5: a row with invalid or non-object JSON keeps its event with empty data."""
    run = make_run(tmp_path, [(0, "a", {"x": 1}), (1, "b", {}), (2, "c", {}), (3, "d", {})])
    conn = sqlite3.connect(run / "events.sqlite")
    conn.execute("UPDATE events SET data = 'not json' WHERE kind = 'b'")
    conn.execute("UPDATE events SET data = '[1, 2]' WHERE kind = 'c'")
    conn.commit()
    conn.close()
    record = load_run(run)
    assert [(e.kind, dict(e.data)) for e in record.events] == [
        ("a", {"x": 1}),
        ("b", {}),
        ("c", {}),
        ("d", {}),
    ]
