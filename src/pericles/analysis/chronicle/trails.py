"""Rebuild each villager's route per day for the day maps (REQ-EXP-009, ADR-0022).

Positions start from the daily snapshots and are replayed through `moved` events (`actor`, `to`);
a newborn is placed where its mother stands (as the engine does). Nothing is invented: a villager
whose position is never recorded has no trail.
"""

from __future__ import annotations

import bisect
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pericles.analysis.chronicle.common import Day, StoryLine
from pericles.analysis.chronicle.load import RunRecord
from pericles.core.events import Event

Point = tuple[int, int]

MOVED_KIND = "moved"
BORN_KIND = "born"
DIED_KIND = "died"


@dataclass(frozen=True)
class Marker:
    pos: Point
    tick: int
    text: str
    who: tuple[str, ...]  # the line's villagers, for the page filter
    tags: tuple[str, ...]  # the line's tags, for the page filter


@dataclass(frozen=True)
class DayMap:
    day: int
    trails: Mapping[str, tuple[Point, ...]]
    ends: Mapping[str, Point]
    buildings: tuple[tuple[str, Point], ...]
    nodes: tuple[tuple[str, Point], ...]
    markers: tuple[Marker, ...]


def _point(value: Any) -> Point | None:
    if (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and all(isinstance(v, int) and not isinstance(v, bool) for v in value)
    ):
        return (value[0], value[1])
    return None


def _items(snapshot: Mapping[str, Any] | None, key: str) -> list[Mapping[str, Any]]:
    world = snapshot.get("world") if snapshot else None
    entries = world.get(key) if isinstance(world, Mapping) else None
    if not isinstance(entries, list):
        return []
    return [e for e in entries if isinstance(e, Mapping)]


def _snapshot_positions(snapshot: Mapping[str, Any]) -> dict[str, Point]:
    found: dict[str, Point] = {}
    for entry in _items(snapshot, "villagers"):
        pos = _point(entry.get("pos"))
        vid = entry.get("id")
        if pos is not None and isinstance(vid, str):
            found[vid] = pos
    return found


def _located(
    snapshot: Mapping[str, Any] | None, key: str, where: str
) -> tuple[tuple[str, Point], ...]:
    found = []
    for entry in _items(snapshot, key):
        kind, pos = entry.get("kind"), _point(entry.get(where))
        if isinstance(kind, str) and pos is not None:
            found.append((kind, pos))
    return tuple(found)


def _extend(route: list[Point], point: Point) -> None:
    """Append `point`, merging it into the last segment when it continues the same straight line."""
    if route and route[-1] == point:
        return
    if len(route) >= 2:
        (x0, y0), (x1, y1) = route[-2], route[-1]
        dx, dy = x1 - x0, y1 - y0
        ex, ey = point[0] - x1, point[1] - y1
        if dx * ey - dy * ex == 0 and dx * ex + dy * ey > 0:
            route[-1] = point
            return
    route.append(point)


class _Replay:
    """Villager positions advanced event by event."""

    def __init__(self) -> None:
        self.pos: dict[str, Point] = {}
        self.routes: dict[str, list[Point]] = {}
        self.recording = False

    def apply(self, event: Event) -> None:
        data = event.data
        if event.kind == MOVED_KIND:
            actor, to = data.get("actor"), _point(data.get("to"))
            if isinstance(actor, str) and to is not None:
                self._place(actor, to)
        elif event.kind == DIED_KIND:
            villager = data.get("villager")
            if isinstance(villager, str):
                self.pos.pop(villager, None)
        elif event.kind == BORN_KIND:
            child, mother = data.get("child"), data.get("mother")
            if isinstance(child, str) and isinstance(mother, str) and mother in self.pos:
                self._place(child, self.pos[mother])

    def where(self, vid: str) -> Point | None:
        """Current position; a villager who died today is still located at their death."""
        if vid in self.pos:
            return self.pos[vid]
        route = self.routes.get(vid)
        return route[-1] if route else None

    def _place(self, vid: str, point: Point) -> None:
        self.pos[vid] = point
        if self.recording:
            _extend(self.routes.setdefault(vid, []), point)

    def start_day(self) -> None:
        self.recording = True
        self.routes = {vid: [pos] for vid, pos in self.pos.items()}


def _flush(
    pending: deque[StoryLine], replay: _Replay, markers: list[Marker], before: int | None
) -> None:
    """Place a marker for each pending line earlier than tick `before` (all when None)."""
    while pending and (before is None or pending[0].tick < before):
        line = pending.popleft()
        where = replay.where(line.who[0]) if line.who else None
        if where is not None:
            markers.append(Marker(where, line.tick, line.text, line.who, line.tags))


def day_maps(record: RunRecord, days: Sequence[Day]) -> list[DayMap]:
    """One `DayMap` per `Day`, in the order given (days are expected in ascending order)."""
    calendar = record.calendar
    ticks = sorted(record.snapshots)
    replay = _Replay()
    cursor = 0
    events = record.events
    applied_snapshot = -1
    maps: list[DayMap] = []
    for day in days:
        day_start = day.index * calendar.ticks_per_day
        # Everything before this day moves positions silently.
        replay.recording = False
        while cursor < len(events) and calendar.day(events[cursor].tick) < day.index:
            replay.apply(events[cursor])
            cursor += 1
        at = bisect.bisect_right(ticks, day_start) - 1
        snapshot = record.snapshots[ticks[at]] if at >= 0 else None
        if at >= 0 and ticks[at] > applied_snapshot:
            applied_snapshot = ticks[at]
            replay.pos = _snapshot_positions(record.snapshots[ticks[at]])
        replay.start_day()

        pending = deque(sorted(day.lines, key=lambda line: line.tick))
        markers: list[Marker] = []
        while cursor < len(events) and calendar.day(events[cursor].tick) == day.index:
            _flush(pending, replay, markers, events[cursor].tick)
            replay.apply(events[cursor])
            cursor += 1
        _flush(pending, replay, markers, None)

        maps.append(
            DayMap(
                day=day.index,
                trails={vid: tuple(route) for vid, route in sorted(replay.routes.items())},
                ends={vid: route[-1] for vid, route in sorted(replay.routes.items())},
                buildings=_located(snapshot, "buildings", "origin"),
                nodes=_located(snapshot, "nodes", "pos"),
                markers=tuple(markers),
            )
        )
    return maps
