"""Day-map trails of the run chronicle (REQ-EXP-009)."""

from pathlib import Path
from typing import Any

import pytest
from chronicle_fixtures import make_run, villager_snapshot

from pericles.analysis.chronicle.common import Day, StoryLine
from pericles.analysis.chronicle.load import RunRecord, load_run
from pericles.analysis.chronicle.trails import DayMap, Marker, day_maps

CONFIG = {"engine": {"tick_minutes": 10, "calendar": {"day_minutes": 1440}}}
TPD = 144  # ticks per day under CONFIG


def moved(tick: int, actor: str, to: list[int]) -> tuple[int, str, dict[str, Any]]:
    return (tick, "moved", {"actor": actor, "to": to})


def record(tmp_path: Path, events: list[Any], snapshots: dict[int, Any] | None = None) -> RunRecord:
    return load_run(make_run(tmp_path, events, snapshots, config=CONFIG))


def snap(tick: int, who: dict[str, list[int]], **world: Any) -> dict[str, Any]:
    snapshot = villager_snapshot(tick, [{"id": v, "pos": p} for v, p in who.items()])
    snapshot["world"].update(world)
    return snapshot


def day(index: int, *lines: StoryLine) -> Day:
    return Day(index, tuple(lines), {})


def line(d: int, tick: int, who: tuple[str, ...], text: str = "x") -> StoryLine:
    return StoryLine(d, tick, "talk", who, text, ())


def maps(rec: RunRecord, *days: Day) -> list[DayMap]:
    return day_maps(rec, list(days))


@pytest.mark.req("REQ-EXP-009")
def test_trail_follows_moved_events(tmp_path: Path) -> None:
    """AC2: the trail is rebuilt from `moved` events; straight runs merge."""
    rec = record(
        tmp_path,
        [
            moved(1, "ada", [1, 0]),
            moved(2, "ada", [2, 0]),
            moved(3, "ada", [3, 0]),
            moved(4, "ada", [3, 1]),
        ],
        {0: snap(0, {"ada": [0, 0]})},
    )
    (m,) = maps(rec, day(0))
    assert m.trails["ada"] == ((0, 0), (3, 0), (3, 1))
    assert m.ends["ada"] == (3, 1)


@pytest.mark.req("REQ-EXP-009")
def test_trail_keeps_corners_and_reversals(tmp_path: Path) -> None:
    """AC2: only same-direction straight runs are merged; a turn back is kept."""
    rec = record(
        tmp_path,
        [moved(1, "ada", [1, 0]), moved(2, "ada", [2, 0]), moved(3, "ada", [1, 0])],
        {0: snap(0, {"ada": [0, 0]})},
    )
    assert maps(rec, day(0))[0].trails["ada"] == ((0, 0), (2, 0), (1, 0))


@pytest.mark.req("REQ-EXP-009")
def test_trail_starts_where_the_previous_day_ended(tmp_path: Path) -> None:
    """AC2: with no snapshot at the start of day 1 the trail continues from day 0's end."""
    rec = record(
        tmp_path,
        [moved(1, "ada", [4, 0]), moved(TPD + 1, "ada", [4, 3])],
        {0: snap(0, {"ada": [0, 0]})},
    )
    first, second = maps(rec, day(0), day(1))
    assert first.ends["ada"] == (4, 0)
    assert second.trails["ada"] == ((4, 0), (4, 3))


@pytest.mark.req("REQ-EXP-009")
def test_a_snapshot_at_the_day_start_wins_over_the_carried_position(tmp_path: Path) -> None:
    """AC2: the start-of-day snapshot is the truth for where each villager begins."""
    rec = record(
        tmp_path,
        [moved(1, "ada", [4, 0])],
        {0: snap(0, {"ada": [0, 0]}), TPD: snap(TPD, {"ada": [9, 9]})},
    )
    assert maps(rec, day(0), day(1))[1].trails["ada"] == ((9, 9),)


@pytest.mark.req("REQ-EXP-009")
def test_a_day_without_moves_still_has_a_stationary_trail(tmp_path: Path) -> None:
    """AC2: a villager who stays put has a one-point trail and an end position."""
    rec = record(tmp_path, [], {0: snap(0, {"ada": [2, 2]})})
    (m,) = maps(rec, day(0))
    assert m.trails["ada"] == ((2, 2),)
    assert m.ends["ada"] == (2, 2)


@pytest.mark.req("REQ-EXP-009")
def test_villager_with_no_snapshot_position(tmp_path: Path) -> None:
    """AC2: an unlocated newborn has no trail; a villager first seen moving starts there."""
    rec = record(
        tmp_path,
        [(1, "born", {"child": "kit", "mother": "ghost"}), moved(2, "zed", [7, 7])],
        {0: snap(0, {"ada": [0, 0]})},
    )
    (m,) = maps(rec, day(0))
    assert "kit" not in m.trails and "kit" not in m.ends
    assert m.trails["zed"] == ((7, 7),)
    assert m.ends["zed"] == (7, 7)


@pytest.mark.req("REQ-EXP-009")
def test_a_newborn_starts_at_its_mothers_position(tmp_path: Path) -> None:
    """AC2: the engine places a child where its mother stands when it is born."""
    rec = record(
        tmp_path,
        [
            moved(1, "mia", [3, 3]),
            (2, "born", {"child": "kit", "mother": "mia"}),
            moved(3, "kit", [3, 4]),
        ],
        {0: snap(0, {"mia": [0, 0]})},
    )
    (m,) = maps(rec, day(0))
    assert m.trails["kit"] == ((3, 3), (3, 4))


@pytest.mark.req("REQ-EXP-009")
def test_markers_sit_where_the_line_happened(tmp_path: Path) -> None:
    """AC2: a line's marker is at its first actor's position at that tick."""
    rec = record(
        tmp_path,
        [moved(1, "ada", [5, 5]), moved(9, "ada", [8, 8]), moved(9, "bram", [1, 1])],
        {0: snap(0, {"ada": [0, 0], "bram": [2, 2]})},
    )
    (m,) = maps(rec, day(0, line(0, 5, ("ada", "bram"), "Ada talked")))
    assert m.markers == (Marker((5, 5), 5, "Ada talked", ("ada", "bram"), ("talk",)),)


@pytest.mark.req("REQ-EXP-009")
def test_marker_skipped_when_the_actor_is_unlocated(tmp_path: Path) -> None:
    """AC2: no position, no marker, no exception."""
    rec = record(tmp_path, [], {0: snap(0, {"ada": [0, 0]})})
    (m,) = maps(rec, day(0, line(0, 3, ("nobody",)), line(0, 4, ())))
    assert m.markers == ()


@pytest.mark.req("REQ-EXP-009")
def test_buildings_and_nodes_from_the_start_of_day_snapshot(tmp_path: Path) -> None:
    """AC2: a day shows the buildings and nodes of the latest snapshot at or before its start."""
    early = snap(
        0,
        {"ada": [0, 0]},
        buildings=[{"kind": "hut", "origin": [1, 2]}],
        nodes=[{"kind": "berry_bush", "pos": [3, 4]}],
    )
    later = snap(
        TPD,
        {"ada": [0, 0]},
        buildings=[{"kind": "hut", "origin": [1, 2]}, {"kind": "mint", "origin": [5, 6]}],
        nodes=[],
    )
    rec = record(tmp_path, [], {0: early, TPD: later})
    a, b, c = maps(rec, day(0), day(1), day(2))
    assert a.buildings == (("hut", (1, 2)),)
    assert a.nodes == (("berry_bush", (3, 4)),)
    assert b.buildings == (("hut", (1, 2)), ("mint", (5, 6)))
    assert b.nodes == ()
    assert c.buildings == b.buildings  # no snapshot of its own: the latest earlier one


@pytest.mark.req("REQ-EXP-009")
def test_no_snapshots_gives_empty_maps(tmp_path: Path) -> None:
    """AC2: a run without snapshots never raises; positions come from events only."""
    rec = record(tmp_path, [moved(1, "ada", [1, 1])])
    (m,) = maps(rec, day(0))
    assert m.buildings == () and m.nodes == ()
    assert m.trails["ada"] == ((1, 1),)


@pytest.mark.req("REQ-EXP-009")
def test_malformed_positions_are_ignored(tmp_path: Path) -> None:
    """AC2: bad `to`, `pos` or `origin` values are skipped."""
    bad = snap(
        0,
        {"ada": [0, 0]},
        buildings=[{"kind": "hut", "origin": "x"}, "junk"],
        nodes=[{"kind": 3, "pos": [1, 1]}],
    )
    bad["world"]["villagers"].append({"id": "eve", "pos": [1]})
    events = [moved(1, "ada", [1, 2]), (2, "moved", {"actor": "ada", "to": None})]
    events[0][2]["to"] = [1.5, 2]
    rec = record(tmp_path, events, {0: bad})
    (m,) = maps(rec, day(0))
    assert m.trails == {"ada": ((0, 0),)}
    assert m.buildings == () and m.nodes == ()


@pytest.mark.req("REQ-EXP-009")
def test_a_villager_who_died_leaves_the_map(tmp_path: Path) -> None:
    """AC2: the trail of the death day ends where they died; later days have no ghost."""
    rec = record(
        tmp_path,
        [moved(1, "ada", [2, 0]), (2, "died", {"villager": "ada", "cause": "old_age"})],
        {0: snap(0, {"ada": [0, 0], "bram": [5, 5]})},
    )
    first, second = maps(rec, day(0), day(1))
    assert first.trails["ada"] == ((0, 0), (2, 0))
    assert first.ends["ada"] == (2, 0)
    assert "ada" not in second.trails and "ada" not in second.ends
    assert "bram" in second.trails


@pytest.mark.req("REQ-EXP-009")
def test_a_villager_absent_from_a_later_snapshot_does_not_appear(tmp_path: Path) -> None:
    """AC2: a start-of-day snapshot replaces the villager set rather than adding to it."""
    rec = record(
        tmp_path,
        [],
        {0: snap(0, {"ada": [0, 0], "bram": [1, 1]}), TPD: snap(TPD, {"bram": [1, 1]})},
    )
    second = maps(rec, day(0), day(1))[1]
    assert set(second.trails) == {"bram"}
    assert set(second.ends) == {"bram"}


@pytest.mark.req("REQ-EXP-009")
def test_the_death_line_has_a_marker_where_they_died(tmp_path: Path) -> None:
    """AC2: the died line keeps its marker at the last position; no trail the next day."""
    rec = record(
        tmp_path,
        [moved(1, "ada", [2, 0]), (2, "died", {"villager": "ada", "cause": "old_age"})],
        {0: snap(0, {"ada": [0, 0]})},
    )
    first, second = maps(rec, day(0, line(0, 2, ("ada",), "Ada died")), day(1))
    assert first.markers == (Marker((2, 0), 2, "Ada died", ("ada",), ("talk",)),)
    assert "ada" not in second.trails


@pytest.mark.req("REQ-EXP-009")
def test_markers_carry_the_line_villagers_and_tags(tmp_path: Path) -> None:
    """AC2: a marker carries its line's villagers and tags, so the page filter can hide it."""
    rec = record(tmp_path, [], {0: snap(0, {"ada": [0, 0], "bram": [2, 2]})})
    gift = StoryLine(0, 3, "talk", ("ada", "bram"), "Ada gave Bram 1 berry.", (), tags=("gift",))
    (m,) = maps(rec, day(0, gift))
    (marker,) = m.markers
    assert marker.who == ("ada", "bram")
    assert marker.tags == ("talk", "gift")
