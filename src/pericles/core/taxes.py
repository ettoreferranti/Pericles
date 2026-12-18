"""Collecting a tax (REQ-SOC-008).

A law with a `tax` rule takes a percentage of what a finished gather or craft produced. Whole
items move at once; what is left over is carried, in hundredths, per payer, law and item
(`state.tax_carry`) until it reaches a whole item. The share leaves the payer for the
beneficiary: the village store, or the first holder of the named office (hands, then home store).
The carry drops by every whole item due, moved or not: what the beneficiary cannot receive (a
full store, no holder) or the payer no longer holds stays with the payer as `shortfall` and is
not owed again, so no backlog builds. A tax is collected in
every enforcement mode and is never a violation.
"""

from __future__ import annotations

from collections.abc import Mapping

from pericles.core import inspection
from pericles.core.buildings import Building, room, village_store
from pericles.core.context import Context
from pericles.core.events import EventSink
from pericles.core.inventory import Tool, capacity_for, put
from pericles.core.laws import Law
from pericles.core.state import Villager, WorldState
from pericles.core.violations import in_scope

PERCENT = 100  # hundredths in a whole item; a unit, not a parameter
VILLAGE, OFFICE = "village", "office"  # `Rule.beneficiary`


def matching(
    ctx: Context,
    state: WorldState,
    act: str,
    building: Building | None,
    item: str,
    payer: Villager | None = None,
) -> list[Law]:
    """The tax laws in force whose rule takes a share of `item` made by `act` at `building`,
    oldest first. `payer` is needed only to judge a `not_may_use` scope."""
    found: list[Law] = []
    for law_id in sorted(state.laws, key=lambda i: (len(i), i)):
        law = state.laws[law_id]
        rule = law.rule
        if rule is None or rule.hook != "tax" or rule.action != act:
            continue
        if rule.item is not None and rule.item != item:
            continue
        if rule.scope is not None and payer is None:
            continue
        if payer is None or in_scope(ctx, state, rule.scope, payer, building):
            found.append(law)
    return found


def collect(
    ctx: Context,
    state: WorldState,
    payer_id: str,
    act: str,
    building: Building | None,
    created: Mapping[str, int],
    sink: EventSink,
) -> None:
    """Apply every tax law to what `payer_id` just made (`created`, item -> qty), each item by
    each matching law in order, and emit a `tax_collected` for each application."""
    if not state.laws:
        return
    payer = state.villagers[payer_id]
    for item in sorted(created):
        left = created[item]  # of what was made, what the payer still holds
        for law in matching(ctx, state, act, building, item, payer):
            assert law.rule is not None and law.rule.pct is not None
            moved = _apply(ctx, state, payer, law, item, left, created[item], sink)
            left -= moved


def _apply(
    ctx: Context,
    state: WorldState,
    payer: Villager,
    law: Law,
    item: str,
    left: int,
    made: int,
    sink: EventSink,
) -> int:
    """One law on one item: carry the share, move what is due, emit the event; how many moved."""
    rule = law.rule
    assert rule is not None and rule.pct is not None
    by_law = state.tax_carry.setdefault(payer.id, {}).setdefault(law.id, {})
    carry = by_law.get(item, 0) + made * rule.pct
    due = carry // PERCENT
    wanted = min(due, left, payer.inventory.count(item))
    tools = payer.inventory.remove(item, wanted) if wanted else []
    to, moved = _receive(ctx, state, rule.beneficiary, rule.office, item, wanted, tools)
    put(ctx.registry, payer.inventory, item, wanted - moved, tools)  # what found no place
    carry -= due * PERCENT
    _store_carry(state, payer.id, law.id, item, carry)
    sink.emit(
        "tax_collected",
        law_id=law.id,
        version=law.version,
        payer=payer.id,
        item=item,
        qty=moved,
        beneficiary=rule.beneficiary,
        to=to,
        carry=carry,
        shortfall=due - moved,
    )
    return moved


def _store_carry(state: WorldState, payer: str, law_id: str, item: str, carry: int) -> None:
    """Keep `carry` only while it is non-zero, so an empty carry never reaches the snapshot."""
    by_law = state.tax_carry[payer][law_id]
    if carry:
        by_law[item] = carry
        return
    by_law.pop(item, None)
    if not by_law:
        del state.tax_carry[payer][law_id]
    if not state.tax_carry[payer]:
        del state.tax_carry[payer]


def _receive(
    ctx: Context,
    state: WorldState,
    beneficiary: str | None,
    office_id: str | None,
    item: str,
    qty: int,
    tools: list[Tool],
) -> tuple[str | None, int]:
    """Hand `qty` of `item` to the beneficiary; return where the items landed (the village
    store's id; for an office the holder's id when any went into their hands, else the id of
    their home store) and how many were received. Where is None when none were."""
    if beneficiary == VILLAGE:
        store = village_store(ctx, state)
        if store is None:
            return None, 0
        fit = _into_store(ctx, state, store, item, qty, tools)
        return (store.id if fit else None), fit
    office = None if office_id is None else state.offices.get(office_id)
    holder = next(
        (
            state.villagers[v]
            for v in (office.holder_ids() if office else ())
            if v in state.villagers
        ),
        None,
    )
    if holder is None:
        return None, 0
    carried = min(qty, capacity_for(ctx.registry, holder.inventory, item, ctx.config.carry_limit))
    put(ctx.registry, holder.inventory, item, carried, tools)
    home = state.buildings.get(holder.home) if holder.home is not None else None
    stored = 0
    if home is not None and home.complete:
        stored = _into_store(ctx, state, home, item, qty - carried, tools)
    if carried:
        return holder.id, carried + stored
    return (home.id if stored and home is not None else None), stored


def _into_store(
    ctx: Context, state: WorldState, store: Building, item: str, qty: int, tools: list[Tool]
) -> int:
    fit = min(qty, room(ctx.registry, store))
    put(ctx.registry, store.storage, item, fit, tools)
    inspection.shifted(state, store, item, fit)
    return fit
