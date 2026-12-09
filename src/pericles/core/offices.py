"""Offices: villager-invented roles with seats, terms, pay and permissions (REQ-SOC-018).

An office is created, amended or abolished (by a meeting, in M3d), each with an event. Its
seats are filled by `seat` and emptied by `unseat`: a vote, the end of a term, a resignation,
death or abolition. `settle` ends due terms and pays holders each period from the source store,
what is there and fits, and reports the rest as `office_pay_short`. What a villager knows of the
offices is `state.office_knowledge` (villager -> office ids, in id order). Duties are free text
and never parsed; `stores` names the stores whose holders inspect them as owners (REQ-SOC-023).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from pericles.core import inspection
from pericles.core.buildings import Building, room, storage_capacity, village_store
from pericles.core.context import Context, reject
from pericles.core.events import EventSink
from pericles.core.intents import Intent, Resign
from pericles.core.inventory import capacity_for, put
from pericles.core.state import WorldState

VILLAGE = "village"
PERMISSION_KINDS = ("fine", "confiscate", "detain", "spend_communal")
REMOVAL_RULES = ("vote",)
CHANGE_KEYS = ("name", "duties", "seats", "pay", "term_days", "permissions", "stores")
UNIVERSAL = "universal"  # how a villager learned an office under `law_awareness: universal`


def office_order(office_id: str) -> tuple[int, str]:
    """`office-2` before `office-10`."""
    return (len(office_id), office_id)


@dataclass(frozen=True)
class Pay:
    """`qty` of `item` every `every_days` days, from `source`: the village store or a building."""

    item: str
    qty: int
    every_days: int
    source: str = VILLAGE

    def to_dict(self) -> dict[str, Any]:
        return {
            "item": self.item,
            "qty": self.qty,
            "every_days": self.every_days,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Pay:
        return cls(
            str(data["item"]),
            int(data["qty"]),
            int(data["every_days"]),
            str(data.get("source", VILLAGE)),
        )


@dataclass(frozen=True)
class Permission:
    """A capability held while seated: `fine`, `confiscate`, `detain` (up to `max_hours`) or
    `spend_communal` (up to `limit` of `item` every `every_days` days)."""

    kind: str
    max_hours: float | None = None
    item: str | None = None
    limit: int | None = None
    every_days: int | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"kind": self.kind}
        for key in ("max_hours", "item", "limit", "every_days"):
            value = getattr(self, key)
            if value is not None:
                data[key] = value
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Permission:
        def optional(key: str, kind: type[Any]) -> Any:
            value = data.get(key)
            return None if value is None else kind(value)

        return cls(
            str(data["kind"]),
            optional("max_hours", float),
            optional("item", str),
            optional("limit", int),
            optional("every_days", int),
        )


@dataclass(frozen=True)
class Seat:
    """One holder: seated at `since_tick`, until `term_end_tick` (None: no term)."""

    villager: str
    since_tick: int
    term_end_tick: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "villager": self.villager,
            "since_tick": self.since_tick,
            "term_end_tick": self.term_end_tick,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Seat:
        end = data.get("term_end_tick")
        return cls(
            str(data["villager"]), int(data["since_tick"]), None if end is None else int(end)
        )


@dataclass(frozen=True)
class Office:
    id: str
    name: str
    duties: str
    seats: int = 1
    holders: tuple[Seat, ...] = ()
    pay: Pay | None = None
    term_days: int | None = None
    permissions: tuple[Permission, ...] = ()
    removal: str = REMOVAL_RULES[0]
    stores: tuple[str, ...] = ()
    created_tick: int = 0

    def holder_ids(self) -> list[str]:
        return [seat.villager for seat in self.holders]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "duties": self.duties,
            "seats": self.seats,
            "holders": [seat.to_dict() for seat in self.holders],
            "pay": None if self.pay is None else self.pay.to_dict(),
            "term_days": self.term_days,
            "permissions": [p.to_dict() for p in self.permissions],
            "removal": self.removal,
            "stores": list(self.stores),
            "created_tick": self.created_tick,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Office:
        pay = data.get("pay")
        term = data.get("term_days")
        return cls(
            id=str(data.get("id", "")),
            name=str(data["name"]),
            duties=str(data["duties"]),
            seats=int(data.get("seats", 1)),
            holders=tuple(Seat.from_dict(s) for s in data.get("holders", ())),
            pay=None if pay is None else Pay.from_dict(pay),
            term_days=None if term is None else int(term),
            permissions=tuple(Permission.from_dict(p) for p in data.get("permissions", ())),
            removal=str(data.get("removal", REMOVAL_RULES[0])),
            stores=tuple(str(s) for s in data.get("stores", ())),
            created_tick=int(data.get("created_tick", 0)),
        )


def _is_store(ctx: Context, state: WorldState, building_id: str) -> bool:
    building = state.buildings.get(building_id)
    return building is not None and storage_capacity(ctx.registry, building) > 0


def office_problem(ctx: Context, state: WorldState, office: Office) -> str | None:
    """The first reason `office` is invalid, or None."""
    config = ctx.config
    for field, cap in (
        ("name", config.office_name_max_chars),
        ("duties", config.office_duties_max_chars),
    ):
        text = str(getattr(office, field)).strip()
        if not text:
            return f"empty {field}"
        if len(text) > cap:
            return f"{field} too long"
    if office.seats < 1:
        return "seats must be at least 1"
    if office.pay is not None:
        problem = _pay_problem(ctx, state, office.pay)
        if problem:
            return problem
    term = office.term_days
    if term is not None and not 1 <= term <= config.max_office_term_days:
        return f"term_days must be in 1..{config.max_office_term_days}"
    if office.removal not in REMOVAL_RULES:
        return f"unknown removal rule {office.removal!r}"
    for permission in office.permissions:
        problem = _permission_problem(ctx, permission)
        if problem:
            return problem
    for store in office.stores:
        if not _is_store(ctx, state, store):
            return f"store {store!r} is not a store"
    return None


def _pay_problem(ctx: Context, state: WorldState, pay: Pay) -> str | None:
    if pay.item not in ctx.registry.items:
        return f"unknown pay item {pay.item!r}"
    if pay.qty < 1:
        return "pay qty must be at least 1"
    if pay.every_days < 1:
        return "pay every_days must be at least 1"
    if pay.source != VILLAGE and not _is_store(ctx, state, pay.source):
        return f"pay source {pay.source!r} is not a store"
    return None


def _permission_problem(ctx: Context, permission: Permission) -> str | None:
    kind = permission.kind
    if kind not in PERMISSION_KINDS:
        return f"unknown permission {kind!r}"
    if kind == "detain" and not (permission.max_hours is not None and permission.max_hours > 0):
        return "detain needs max_hours above 0"
    if kind == "spend_communal":
        if permission.item not in ctx.registry.items:
            return f"unknown spend_communal item {permission.item!r}"
        if permission.limit is None or permission.limit < 1:
            return "spend_communal limit must be at least 1"
        if permission.every_days is None or permission.every_days < 1:
            return "spend_communal every_days must be at least 1"
    return None


def _trimmed(office: Office) -> Office:
    return replace(office, name=office.name.strip(), duties=office.duties.strip())


def create(
    ctx: Context, state: WorldState, draft: Office, meeting: str | None, sink: EventSink
) -> str | None:
    """Create `draft` as `office-<n>` with no holders; return a rejection reason or None.
    Under `law_awareness: universal` every living adult learns it at once."""
    problem = office_problem(ctx, state, draft)
    if problem:
        return problem
    state.next_office += 1
    office = replace(
        _trimmed(draft), id=f"office-{state.next_office}", holders=(), created_tick=state.tick
    )
    state.offices[office.id] = office
    sink.emit("office_created", office=office.to_dict(), meeting=meeting)
    if ctx.config.law_awareness == UNIVERSAL:
        for villager_id in sorted(state.villagers):
            if state.villagers[villager_id].adult:
                learn_office(state, villager_id, office.id, UNIVERSAL, sink)
    return None


def amend(
    ctx: Context,
    state: WorldState,
    office_id: str,
    change: Mapping[str, Any],
    meeting: str | None,
    sink: EventSink,
) -> str | None:
    """Amend `office_id` with `change` (any of `CHANGE_KEYS`, in record form); its holders keep
    their seats and terms. Return a rejection reason or None."""
    current = state.offices.get(office_id)
    if current is None:
        return "unknown_office"
    if not change:
        return "empty change"
    unknown = sorted(set(change) - set(CHANGE_KEYS))
    if unknown:
        return f"unknown change {unknown[0]!r}"
    merged = current.to_dict()
    merged.update(change)
    candidate = Office.from_dict(merged)
    problem = office_problem(ctx, state, candidate)
    if problem:
        return problem
    if candidate.seats < len(current.holders):
        return "seats_below_holders"
    amended = _trimmed(candidate)
    state.offices[office_id] = amended
    sink.emit("office_amended", office=amended.to_dict(), change=dict(change), meeting=meeting)
    dropped = [store for store in current.stores if store not in amended.stores]
    for seat in amended.holders:
        _drop_views(state, dropped, seat.villager)
        _first_views(state, amended, seat.villager)
    return None


def abolish(
    ctx: Context, state: WorldState, office_id: str, meeting: str | None, sink: EventSink
) -> str | None:
    """Abolish `office_id`: every seat is vacated (`abolished`) and no one knows it any more."""
    office = state.offices.get(office_id)
    if office is None:
        return "unknown_office"
    sink.emit("office_abolished", office_id=office_id, holders=office.holder_ids(), meeting=meeting)
    for villager_id in office.holder_ids():
        unseat(state, office_id, villager_id, "abolished", sink)
    del state.offices[office_id]
    for known in state.office_knowledge.values():
        if office_id in known:
            known.remove(office_id)
    return None


def seat(
    ctx: Context,
    state: WorldState,
    office_id: str,
    villager: str,
    replaces: str | None,
    meeting: str | None,
    sink: EventSink,
) -> str | None:
    """Seat `villager` in `office_id`, in place of holder `replaces` (who is `removed`) when
    given. A full office needs `replaces`; re-seating a holder restarts their term. Who may be
    elected is the election's concern, not this one's. Return a rejection reason or None."""
    office = state.offices.get(office_id)
    if office is None:
        return "unknown_office"
    if villager not in state.villagers:
        return "unknown_villager"
    holders = office.holder_ids()
    if replaces is not None and replaces not in holders:
        return "not_holder"
    if replaces is None and villager not in holders and len(holders) >= office.seats:
        return "office_full"
    if replaces is not None and replaces != villager:
        unseat(state, office_id, replaces, "removed", sink)
        office = state.offices[office_id]
    term = office.term_days
    days = ctx.config.calendar.ticks_per_day
    new = Seat(villager, state.tick, None if term is None else state.tick + term * days)
    seats = list(office.holders)
    at = next((i for i, s in enumerate(seats) if s.villager == villager), None)
    if at is None:
        seats.append(new)
    else:
        seats[at] = new
    office = replace(office, holders=tuple(seats))
    state.offices[office_id] = office
    sink.emit(
        "office_seated",
        office_id=office_id,
        villager=villager,
        term_end_tick=new.term_end_tick,
        replaces=replaces,
        meeting=meeting,
        office_name=office.name,
    )
    _first_views(state, office, villager)
    return None


def _first_views(state: WorldState, office: Office, villager: str) -> None:
    """A holder's first view of each of the office's stores, so a theft before their first
    look is still found."""
    for store in office.stores:
        building = state.buildings.get(store)
        if building is not None:
            inspection.first_view(state, villager, building)


def _drop_views(state: WorldState, stores: Sequence[str], villager: str) -> None:
    """Forget `villager`'s view of each of `stores` they no longer own or keep, so that if they
    keep it again they look afresh and what left it meanwhile is never found as a loss."""
    for store in stores:
        building = state.buildings.get(store)
        if building is not None and (
            villager in building.ownership.owners or villager in inspection.keepers(state, building)
        ):
            continue
        inspection.drop_view(state, villager, store)


def unseat(
    state: WorldState, office_id: str, villager: str, reason: str, sink: EventSink
) -> str | None:
    """Vacate `villager`'s seat in `office_id` for `reason`; return a rejection reason or None."""
    office = state.offices.get(office_id)
    if office is None:
        return "unknown_office"
    if villager not in office.holder_ids():
        return "not_holder"
    holders = tuple(s for s in office.holders if s.villager != villager)
    state.offices[office_id] = replace(office, holders=holders)
    _drop_views(state, office.stores, villager)
    sink.emit(
        "office_vacated",
        office_id=office_id,
        villager=villager,
        reason=reason,
        office_name=office.name,
    )
    return None


def vacate_all(state: WorldState, villager: str, reason: str, sink: EventSink) -> None:
    """Vacate every seat `villager` holds, in office id order."""
    for office_id in sorted(state.offices, key=office_order):
        if villager in state.offices[office_id].holder_ids():
            unseat(state, office_id, villager, reason, sink)


def resign(ctx: Context, state: WorldState, intent: Intent, sink: EventSink) -> None:
    """A holder leaves their seat, from anywhere (`office_vacated{resigned}`)."""
    assert isinstance(intent, Resign)
    reason = unseat(state, intent.office, intent.actor, "resigned", sink)
    if reason is not None:
        reject(sink, intent, reason)


def learn_office(
    state: WorldState, villager: str, office_id: str, how: str, sink: EventSink
) -> None:
    """Record that `villager` knows of `office_id`; a no-op if they already do."""
    known = state.office_knowledge.setdefault(villager, [])
    if office_id in known:
        return
    known.append(office_id)
    known.sort(key=office_order)
    sink.emit("office_learned", villager=villager, office_id=office_id, how=how)


def holds(state: WorldState, villager: str, kind: str) -> list[tuple[Office, Permission]]:
    """The permissions of `kind` that `villager` holds through their seats, by office id."""
    found: list[tuple[Office, Permission]] = []
    for office_id in sorted(state.offices, key=office_order):
        office = state.offices[office_id]
        if villager in office.holder_ids():
            found += [(office, p) for p in office.permissions if p.kind == kind]
    return found


def settle(ctx: Context, state: WorldState, sink: EventSink) -> None:
    """Pay the holders whose period is up, then end the terms that are due."""
    for office_id in sorted(state.offices, key=office_order):
        office = state.offices[office_id]
        for held in office.holders:
            if office.pay is not None and _payday(ctx, state, office.pay, held):
                _pay(ctx, state, office, office.pay, held.villager, sink)
        for held in office.holders:
            if held.term_end_tick is not None and state.tick >= held.term_end_tick:
                unseat(state, office_id, held.villager, "term_end", sink)


def _payday(ctx: Context, state: WorldState, pay: Pay, held: Seat) -> bool:
    served = state.tick - held.since_tick
    return served > 0 and served % (pay.every_days * ctx.config.calendar.ticks_per_day) == 0


def _source(ctx: Context, state: WorldState, pay: Pay) -> Building | None:
    if pay.source == VILLAGE:
        return village_store(ctx, state)
    building = state.buildings.get(pay.source)
    if building is None or storage_capacity(ctx.registry, building) == 0:
        return None
    return building


def _pay(
    ctx: Context, state: WorldState, office: Office, pay: Pay, holder: str, sink: EventSink
) -> None:
    """Move `pay` from its source to `holder`: what they can carry, then what their home store
    has room for. What is missing or does not fit stays in the source and is short."""
    villager = state.villagers[holder]
    source = _source(ctx, state, pay)
    available = 0 if source is None else source.storage.count(pay.item)
    wanted = min(pay.qty, available)
    carried = min(
        wanted, capacity_for(ctx.registry, villager.inventory, pay.item, ctx.config.carry_limit)
    )
    home = state.buildings.get(villager.home) if villager.home is not None else None
    if home is not None and (home is source or not home.complete):
        home = None
    stored = 0 if home is None else min(wanted - carried, room(ctx.registry, home))
    paid = carried + stored
    if source is not None and paid:
        tools = source.storage.remove(pay.item, paid)
        inspection.shifted(state, source, pay.item, -paid)
        put(ctx.registry, villager.inventory, pay.item, carried, tools)
        if home is not None and stored:
            put(ctx.registry, home.storage, pay.item, stored, tools)
            inspection.shifted(state, home, pay.item, stored)
        sink.emit(
            "office_pay",
            office_id=office.id,
            holder=holder,
            items={pay.item: paid},
            source=source.id,
        )
    if paid < pay.qty:
        sink.emit(
            "office_pay_short",
            office_id=office.id,
            holder=holder,
            owed={pay.item: pay.qty},
            paid={pay.item: paid} if paid else {},
            shortfall={pay.item: pay.qty - paid},
            source=None if source is None else source.id,
            office_name=office.name,
        )
