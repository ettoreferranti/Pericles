"""Permissions: what an office holder may do while seated (REQ-SOC-020).

`fine` and `confiscate` apply an M3c penalty for the village (cause `office`). `detain` keeps a
villager near a complete building for some hours: their moves that leave `detain_reach` of its
footprint are rejected with `detained`, and their needs go on as ever. `release` ends a
detention, by any holder of `detain`. `spend_communal` moves an item from the village store to a
villager or a construction site, up to the permission's limit within its window. A use without
the permission is rejected with `no_permission`; the first seat whose permission allows the use
names the office. Every use emits `permission_used`, whose `target_had_violation` (a
`law_violation` by the target within `report_window_hours` before the use) is for the analyst
only. A detention ends on time, when its building is gone or with its detainee's death; a
holder leaving office does not end the detentions they made.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pericles.core import inspection, offices
from pericles.core.buildings import Building, remaining_cost, village_store
from pericles.core.context import Context, reject
from pericles.core.events import EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import (
    Bundle,
    Confiscate,
    Detain,
    Fine,
    Intent,
    MoveTo,
    Release,
    SpendCommunal,
)
from pericles.core.inventory import capacity_for, put
from pericles.core.laws import Penalty
from pericles.core.offices import Office, Permission
from pericles.core.penalties import MINUTES_PER_HOUR, OFFICE, apply_penalty, report_window
from pericles.core.state import Villager, WorldState

DETAIN = "detain"
RELEASE = "release"  # `permission_used.permission` of a release, which uses `detain`
TIME, RELEASED, DIED, BUILDING_GONE = "time", "release", "died", "building_gone"


@dataclass(frozen=True)
class Detention:
    """`target` is held at `building` by `by` (as `office_id`) from `since_tick` until
    `until_tick`, for `reason`."""

    target: str
    by: str
    office_id: str
    building: str
    since_tick: int
    until_tick: int
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "by": self.by,
            "office_id": self.office_id,
            "building": self.building,
            "since_tick": self.since_tick,
            "until_tick": self.until_tick,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Detention:
        return cls(
            str(data["target"]),
            str(data["by"]),
            str(data["office_id"]),
            str(data["building"]),
            int(data["since_tick"]),
            int(data["until_tick"]),
            str(data["reason"]),
        )


def held(state: WorldState, villager: str, kind: str) -> tuple[Office, Permission] | None:
    """The first seat (by office id) through which `villager` holds `kind`, or None."""
    found = offices.holds(state, villager, kind)
    return found[0] if found else None


def target_had_violation(ctx: Context, state: WorldState, target: str | None, tick: int) -> bool:
    """Whether `target` committed a `law_violation` within `report_window_hours` before `tick`
    (analyst only)."""
    if target is None:
        return False
    since = tick - report_window(ctx)
    return any(since <= t <= tick for t in state.violation_ticks.get(target, ()))


def _used(
    ctx: Context,
    state: WorldState,
    holder: str,
    office: Office,
    permission: str,
    target: str | None,
    reason: str,
    sink: EventSink,
    *,
    items: Bundle | None = None,
    hours: float | None = None,
    to: str | None = None,
) -> None:
    sink.emit(
        "permission_used",
        holder=holder,
        office_id=office.id,
        permission=permission,
        target=target,
        reason=reason,
        items=None if items is None else {item: qty for item, qty in sorted(items)},
        hours=hours,
        to=to,
        target_had_violation=target_had_violation(ctx, state, target, state.tick),
    )


def _valid(ctx: Context, items: Bundle) -> bool:
    names = [item for item, _ in items]
    return (
        bool(items)
        and len(set(names)) == len(names)
        and all(item in ctx.registry.items and qty >= 1 for item, qty in items)
    )


def penalise(ctx: Context, state: WorldState, intent: Intent, sink: EventSink) -> None:
    """`fine` or `confiscate`: an M3c penalty of `items` on any villager, for the village."""
    assert isinstance(intent, (Fine, Confiscate))
    seat = held(state, intent.actor, intent.kind)
    if seat is None:
        return reject(sink, intent, "no_permission")
    if intent.target not in state.villagers:
        return reject(sink, intent, "unknown_target")
    if not _valid(ctx, intent.items):
        return reject(sink, intent, "bad_items")
    office = seat[0]
    _used(
        ctx,
        state,
        intent.actor,
        office,
        intent.kind,
        intent.target,
        intent.reason,
        sink,
        items=intent.items,
    )
    penalty = Penalty(intent.kind, tuple(sorted(intent.items)), "village")
    apply_penalty(
        ctx,
        state,
        intent.target,
        penalty,
        None,
        OFFICE,
        None,
        sink,
        office=office.id,
        holder=intent.actor,
    )
    return None


def _distance(ctx: Context, pos: Coord, building: Building) -> int:
    """Manhattan tiles from `pos` to the nearest tile of `building`'s footprint (its origin,
    for a building with none)."""
    width, height = ctx.registry.buildings[building.kind].footprint
    origin = building.origin
    dx = max(origin.x - pos.x, 0, pos.x - (origin.x + max(width, 1) - 1))
    dy = max(origin.y - pos.y, 0, pos.y - (origin.y + max(height, 1) - 1))
    return dx + dy


def _ticks(ctx: Context, hours: float) -> int:
    return max(1, round(hours * MINUTES_PER_HOUR / ctx.config.calendar.tick_minutes))


def detain(ctx: Context, state: WorldState, intent: Intent, sink: EventSink) -> None:
    """Hold a villager within reach at a complete building near them, for no longer than the
    permission's `max_hours`; a new detention of the same villager replaces the old one."""
    assert isinstance(intent, Detain)
    seats = offices.holds(state, intent.actor, DETAIN)
    if not seats:
        return reject(sink, intent, "no_permission")
    target = state.villagers.get(intent.target)
    if target is None:
        return reject(sink, intent, "unknown_target")
    if not intent.hours > 0:
        return reject(sink, intent, "bad_hours")
    allowed = [
        office
        for office, permission in seats
        if permission.max_hours is not None and intent.hours <= permission.max_hours
    ]
    if not allowed:
        return reject(sink, intent, "over_limit")
    building = state.buildings.get(intent.building)
    if building is None:
        return reject(sink, intent, "unknown_building")
    if not building.complete:
        return reject(sink, intent, "incomplete")
    holder = state.villagers[intent.actor]
    if holder.pos.manhattan(target.pos) > ctx.config.intervene_reach:
        return reject(sink, intent, "out_of_reach")
    if _distance(ctx, target.pos, building) > ctx.config.detain_reach:
        return reject(sink, intent, "not_at_location")
    office = allowed[0]
    _used(
        ctx,
        state,
        intent.actor,
        office,
        DETAIN,
        intent.target,
        intent.reason,
        sink,
        hours=intent.hours,
    )
    _stop(target, sink)
    detention = Detention(
        target=intent.target,
        by=intent.actor,
        office_id=office.id,
        building=building.id,
        since_tick=state.tick,
        until_tick=state.tick + _ticks(ctx, intent.hours),
        reason=intent.reason,
    )
    state.detentions[intent.target] = detention
    sink.emit(
        "detained",
        target=intent.target,
        by=intent.actor,
        building=building.id,
        until_tick=detention.until_tick,
        reason=intent.reason,
        office_id=office.id,
        office_name=office.name,
        hours=intent.hours,
        building_kind=building.kind,
    )
    return None


def _stop(villager: Villager, sink: EventSink) -> None:
    if villager.path:
        villager.path = []
        villager.move_progress = 0.0
        sink.emit("stopped", actor=villager.id, at=list(villager.pos))


def release(ctx: Context, state: WorldState, intent: Intent, sink: EventSink) -> None:
    """End a detention early, as any holder of a `detain` permission."""
    assert isinstance(intent, Release)
    seat = held(state, intent.actor, DETAIN)
    if seat is None:
        return reject(sink, intent, "no_permission")
    if intent.target not in state.detentions:
        return reject(sink, intent, "not_detained")
    _used(ctx, state, intent.actor, seat[0], RELEASE, intent.target, intent.reason, sink)
    _end(state, intent.target, intent.actor, RELEASED, sink)
    return None


def _end(state: WorldState, target: str, by: str | None, reason: str, sink: EventSink) -> None:
    del state.detentions[target]
    sink.emit("released", target=target, by=by, reason=reason)


def confines(ctx: Context, state: WorldState, intent: MoveTo) -> bool:
    """Whether `intent` would take a detainee beyond `detain_reach` of their building."""
    detention = state.detentions.get(intent.actor)
    if detention is None:
        return False
    building = state.buildings.get(detention.building)
    if building is None:  # released with `building_gone` at the end of the tick
        return False
    return _distance(ctx, intent.target, building) > ctx.config.detain_reach


def release_dead(state: WorldState, villager: str, sink: EventSink) -> None:
    """A detainee who dies is released (`died`)."""
    if villager in state.detentions:
        _end(state, villager, None, DIED, sink)


def _window_uses(
    ctx: Context, state: WorldState, office: str, item: str, days: int
) -> list[list[int]]:
    """The uses of `office`'s `spend_communal` of `item` within the last `days` days, pruned."""
    since = state.tick - days * ctx.config.calendar.ticks_per_day
    by_item = state.spent.get(office, {})
    kept = [use for use in by_item.get(item, []) if use[0] > since]
    if kept:
        state.spent.setdefault(office, {})[item] = kept
    elif item in by_item:
        del by_item[item]
        if not by_item:
            del state.spent[office]
    return kept


def spend(ctx: Context, state: WorldState, intent: Intent, sink: EventSink) -> None:
    """Move `qty` of `item` from the village store to a villager or a construction site."""
    assert isinstance(intent, SpendCommunal)
    seats = [
        (office, permission)
        for office, permission in offices.holds(state, intent.actor, "spend_communal")
        if permission.item == intent.item
    ]
    if not seats:
        return reject(sink, intent, "no_permission")
    recipient = state.villagers.get(intent.to)
    site = state.buildings.get(intent.to)
    if recipient is None and (site is None or site.complete):
        return reject(sink, intent, "unknown_target")
    if intent.qty < 1:
        return reject(sink, intent, "bad_quantity")
    office = None
    for candidate, permission in seats:
        assert permission.limit is not None and permission.every_days is not None
        uses = _window_uses(ctx, state, candidate.id, intent.item, permission.every_days)
        if sum(qty for _, qty in uses) + intent.qty <= permission.limit:
            office = candidate
            break
    if office is None:
        return reject(sink, intent, "over_limit")
    store = village_store(ctx, state)
    if store is None:
        return reject(sink, intent, "no_store")
    if store.storage.count(intent.item) < intent.qty:
        return reject(sink, intent, "missing_items")
    item, qty = intent.item, intent.qty
    if recipient is not None:
        room = capacity_for(ctx.registry, recipient.inventory, item, ctx.config.carry_limit)
        if room < qty:
            return reject(sink, intent, "carry_limit")
    else:
        assert site is not None
        if qty > remaining_cost(site, ctx.registry).get(item, 0):
            return reject(sink, intent, "not_needed")
    _used(
        ctx,
        state,
        intent.actor,
        office,
        "spend_communal",
        None,
        intent.reason,
        sink,
        items=((item, qty),),
        to=intent.to,
    )
    tools = store.storage.remove(item, qty)
    inspection.shifted(state, store, item, -qty)
    if recipient is not None:
        put(ctx.registry, recipient.inventory, item, qty, tools)
    else:
        assert site is not None
        site.delivered[item] = site.delivered.get(item, 0) + qty
    state.spent.setdefault(office.id, {}).setdefault(item, []).append([state.tick, qty])
    return None


def settle(ctx: Context, state: WorldState, sink: EventSink) -> None:
    """End the detentions whose building is gone or whose time is up with this tick, in
    detainee order, and forget violations older than the report window."""
    for target in sorted(state.detentions):
        detention = state.detentions[target]
        building = state.buildings.get(detention.building)
        if building is None or not building.complete:
            _end(state, target, None, BUILDING_GONE, sink)
        elif state.tick + 1 >= detention.until_tick:
            _end(state, target, None, TIME, sink)
    since = state.tick - report_window(ctx)
    for villager in sorted(state.violation_ticks):
        kept = [t for t in state.violation_ticks[villager] if t >= since]
        if kept:
            state.violation_ticks[villager] = kept
        else:
            del state.violation_ticks[villager]
