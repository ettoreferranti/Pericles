"""Loss discovery: owners notice what went missing from their stores (REQ-SOC-023).

Core keeps, per owner and store, the contents the owner last saw (`WorldState.store_seen`) and
when (`store_seen_at`). An owner using their store, or inspecting it, compares it with that view:
a decrease is a loss and is reported without any culprit. Use by a co-owner or a partner is
explained, so it shifts each other owner's view by exactly what moved; it never resets it, or an
earlier theft would be hidden."""

from __future__ import annotations

from pericles.core.buildings import COMMUNAL, Building, may_use
from pericles.core.events import EventSink
from pericles.core.state import WorldState


def _view_of(state: WorldState, owner: str, store: str) -> dict[str, int] | None:
    return state.store_seen.get(owner, {}).get(store)


def keepers(state: WorldState, building: Building) -> list[str]:
    """The holders of offices whose `stores` list `building`, other than its owners, by id:
    they watch it as owners do (REQ-SOC-023 AC1, M3d). Only a communal store is kept: one that
    has since become a villager's has no keepers (R25)."""
    if building.ownership.kind != COMMUNAL:
        return []
    owners = set(building.ownership.owners)
    return sorted(
        {
            seat.villager
            for office in state.offices.values()
            if building.id in office.stores
            for seat in office.holders
        }
        - owners
    )


def moved(
    state: WorldState, actor: str, building: Building, item: str, delta: int, sink: EventSink
) -> None:
    """Note that `actor` has just moved `delta` of `item` into (+) or out of (-) `building`.

    The owner or keeper who moved it inspects: a loss is whatever fell short of their last view,
    counting their own move as explained, and the contents are then recorded. A co-owner or
    partner moving it shifts each owner's view by `delta`. Anyone else changes nothing: what they
    take is exactly what the owner will find missing. A keeper's view shifts with every deposit
    and with what owners and other keepers move, since everyone may use a communal store."""
    owners = building.ownership.owners
    watching = keepers(state, building)
    for owner in owners:
        if owner == actor:
            _inspect(state, owner, building, sink, explained={item: delta})
        elif owner in state.store_seen and may_use(state.villagers[actor], building, state):
            _shift(state, owner, building, item, delta)
    for keeper in watching:
        if keeper == actor:
            _inspect(state, keeper, building, sink, explained={item: delta})
        elif delta > 0 or actor in owners or actor in watching:
            _shift(state, keeper, building, item, delta)


def _shift(state: WorldState, viewer: str, building: Building, item: str, delta: int) -> None:
    seen = _view_of(state, viewer, building.id)
    if seen is not None:
        seen[item] = seen.get(item, 0) + delta


def shifted(state: WorldState, building: Building, item: str, delta: int) -> None:
    """Note that `delta` of `item` went into (+) or out of (-) `building` by the world's own
    doing (a penalty), not anyone's use: every owner's view shifts by it, so the change is never
    found later as a loss and never hides an earlier one."""
    for owner in [*building.ownership.owners, *keepers(state, building)]:
        seen = _view_of(state, owner, building.id)
        if seen is not None:
            seen[item] = max(0, seen.get(item, 0) + delta)


def inspect_store(state: WorldState, owner: str, building: Building, sink: EventSink) -> None:
    """The explicit inspection of `building` by `owner` or a keeper; anyone else does
    nothing."""
    if owner in building.ownership.owners or owner in keepers(state, building):
        _inspect(state, owner, building, sink, explained={})


def _record(state: WorldState, owner: str, building: Building) -> None:
    contents = dict(sorted(building.storage.totals().items()))
    state.store_seen.setdefault(owner, {})[building.id] = contents
    state.store_seen_at.setdefault(owner, {})[building.id] = state.tick


def _inspect(
    state: WorldState,
    owner: str,
    building: Building,
    sink: EventSink,
    explained: dict[str, int],
) -> None:
    villager = state.villagers.get(owner)
    if villager is None or not villager.adult:
        return
    seen = _view_of(state, owner, building.id)
    contents = building.storage.totals()
    if seen is not None:
        # what the owner expected to find: their last view, moved by what they just did
        expected = {i: seen.get(i, 0) + explained.get(i, 0) for i in {*seen, *explained}}
        missing = {
            item: qty - contents.get(item, 0)
            for item, qty in sorted(expected.items())
            if qty > contents.get(item, 0)
        }
        if missing:
            sink.emit(
                "loss_discovered",
                owner=owner,
                store=building.id,
                items=missing,
                since_tick=state.store_seen_at[owner][building.id],
                until_tick=state.tick,
            )
            state.meetings.losses_since.add(missing)  # for the next assembly's report
    _record(state, owner, building)


def first_view(state: WorldState, viewer: str, building: Building) -> None:
    """Give adult `viewer` a view of `building` as of now, unless they already have one."""
    villager = state.villagers.get(viewer)
    if villager is not None and villager.adult and _view_of(state, viewer, building.id) is None:
        _record(state, viewer, building)


def drop_view(state: WorldState, viewer: str, store: str) -> None:
    """Forget `viewer`'s view of `store`, if any (they no longer keep it)."""
    state.store_seen.get(viewer, {}).pop(store, None)
    state.store_seen_at.get(viewer, {}).pop(store, None)


def seed_views(state: WorldState, building: Building | None = None) -> None:
    """Give every adult owner a first view of `building` (default: every owned building), as of
    now, so a theft before the owner's first use is still found."""
    for found in state.buildings.values() if building is None else (building,):
        for owner in found.ownership.owners:
            villager = state.villagers.get(owner)
            if villager is not None and villager.adult:
                _record(state, owner, found)
