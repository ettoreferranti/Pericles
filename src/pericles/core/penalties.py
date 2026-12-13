"""Penalties, detection and claims (REQ-SOC-014, REQ-SOC-015).

A law's `penalty` applies automatically by mode. `certain` applies at once and emits one public
`law_notice`. `on_detection` waits in `state.pending_detection` until an awake adult witnessed the
act, or a claim (`claim_made`, or an accusation `board_posted`) names the violator and the act
within `report_window_hours`; either consumes the detection. `by_villagers` and `block` do
nothing here. The version of the law in force at the act decides the penalty, whatever happens to
the law afterwards. A claim about something that did not happen matches no pending violation, so
it fires nothing.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pericles.core import inspection
from pericles.core.buildings import COMMUNAL, Building, may_use, room, village_store
from pericles.core.context import Context
from pericles.core.events import Event, EventSink
from pericles.core.inventory import Inventory, Tool, capacity_for, put
from pericles.core.laws import Law, Penalty
from pericles.core.state import Villager, WorldState
from pericles.core.watch import AT_BUILDING

ON_DETECTION, CERTAIN = "on_detection", "certain"  # law modes
SEEN, REPORTED, ALWAYS = "seen", "reported", "always"  # `penalty_applied.cause` (or `trial`)
OFFICE = "office"  # `penalty_applied.cause` of a fine or confiscation by an office holder
TOOK_FROM, BROKE_LAW = "took_from", "broke_law"
BOARD_POSTED, CLAIM_MADE = "board_posted", "claim_made"
MINUTES_PER_HOUR = 60  # a unit, not a parameter


@dataclass
class Pending:
    """A violation of an `on_detection` law awaiting detection: who broke which version of
    which law, by which act, against whom (a store's first other owner, for a take), when, until
    when a claim counts, and whether an awake adult already witnessed it."""

    actor: str
    law_id: str
    version: int
    act: str
    victim: str | None
    victims: list[str]
    tick: int
    deadline: int
    witnessed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "actor": self.actor,
            "law_id": self.law_id,
            "version": self.version,
            "act": self.act,
            "victim": self.victim,
            "victims": list(self.victims),
            "tick": self.tick,
            "deadline": self.deadline,
            "witnessed": self.witnessed,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Pending:
        victim = data["victim"]
        return cls(
            actor=str(data["actor"]),
            law_id=str(data["law_id"]),
            version=int(data["version"]),
            act=str(data["act"]),
            victim=None if victim is None else str(victim),
            victims=[str(v) for v in data.get("victims", [] if victim is None else [victim])],
            tick=int(data["tick"]),
            deadline=int(data["deadline"]),
            witnessed=bool(data["witnessed"]),
        )


def _witnessed(ctx: Context, state: WorldState, actor: Villager) -> bool:
    """Whether an awake adult other than `actor` is within witnessing range of them: the
    `watch_radius` for a guard or patroller, else the `witness_radius`."""
    from pericles.core.life import sleeping  # life imports violations, which imports this module

    config = ctx.config
    for other in state.villagers.values():
        if other is actor or not other.adult or sleeping(other):
            continue
        watching = other.watch is not None and other.watch.mode in AT_BUILDING
        reach = config.watch_radius if watching else config.witness_radius
        if other.pos.manhattan(actor.pos) <= reach:
            return True
    return False


def _victim(actor: str, act: str, building: Building | None) -> str | None:
    """The first owner, by id, of the store a take was from, other than the taker."""
    if act != "take" or building is None:
        return None
    owners = [owner for owner in building.ownership.owners if owner != actor]
    return owners[0] if owners else None


def _rightful_users(
    state: WorldState, actor: str, act: str, building: Building | None
) -> list[str]:
    """Everyone a true `took_from` claim may name as the one taken from: whoever may use the
    store (its owners and their partners), other than the taker, by id."""
    if act != "take" or building is None:
        return []
    return [
        vid
        for vid, other in sorted(state.villagers.items())
        if vid != actor and may_use(other, building, state)
    ]


def report_window(ctx: Context) -> int:
    """`report_window_hours` in ticks, at least 1."""
    config = ctx.config
    minutes = config.report_window_hours * MINUTES_PER_HOUR
    return max(1, round(minutes / config.calendar.tick_minutes))


def record(
    ctx: Context,
    state: WorldState,
    actor_id: str,
    law_id: str,
    act: str,
    building: Building | None,
    sink: EventSink,
) -> None:
    """Handle the penalty of `law_id`, whose rule `actor_id`'s `act` has just broken, by mode."""
    law = state.laws[law_id]
    if law.penalty is None or law.mode not in (ON_DETECTION, CERTAIN):
        return
    victim = _victim(actor_id, act, building)
    if law.mode == CERTAIN:
        sink.emit(
            "law_notice",
            law_id=law_id,
            actor=actor_id,
            act=act,
            penalty=law.penalty.to_dict(),
        )
        apply_penalty(ctx, state, actor_id, law.penalty, law_id, ALWAYS, victim, sink)
        return
    window = report_window(ctx)
    state.pending_detection.append(
        Pending(
            actor_id,
            law_id,
            law.version,
            act,
            victim,
            _rightful_users(state, actor_id, act, building),
            state.tick,
            state.tick + window,
            _witnessed(ctx, state, state.villagers[actor_id]),
        )
    )


def _law_version(state: WorldState, law_id: str, version: int) -> Law | None:
    """The given version of a law, in force or superseded or repealed."""
    for law in [*state.law_history, *state.laws.values()]:
        if law.id == law_id and law.version == version:
            return law
    return None


def _claims(events: list[Event]) -> list[Mapping[str, Any]]:
    """The claims among `events`: dialogue claims and accusation posts."""
    return [
        event.data
        for event in events
        if event.kind == CLAIM_MADE or (event.kind == BOARD_POSTED and event.data.get("accusation"))
    ]


def _matches(pending: Pending, claim: Mapping[str, Any]) -> bool:
    """A true claim names the violator and either `took_from` the right victim or `broke_law`
    with the violated law's id."""
    if claim.get("about") != pending.actor:
        return False
    if claim.get("act") == TOOK_FROM:
        named = claim.get("victim")
        return pending.act == "take" and (named in pending.victims or named == pending.victim)
    return claim.get("act") == BROKE_LAW and claim.get("law_id") == pending.law_id


def settle(ctx: Context, state: WorldState, sink: EventSink) -> None:
    """Penalise the pending violations a witness or a true claim has now detected, and drop the
    ones whose window has closed."""
    if not state.pending_detection:
        return
    claims = _claims(list(sink.events))
    keep: list[Pending] = []
    fired: list[Pending] = []
    for pending in state.pending_detection:
        if pending.witnessed or any(_matches(pending, c) for c in claims):
            fired.append(pending)
        elif state.tick < pending.deadline:
            keep.append(pending)
    state.pending_detection = keep
    for pending in fired:
        law = _law_version(state, pending.law_id, pending.version)
        if law is not None and law.penalty is not None:
            apply_penalty(
                ctx,
                state,
                pending.actor,
                law.penalty,
                pending.law_id,
                SEEN if pending.witnessed else REPORTED,
                pending.victim,
                sink,
            )


Source = tuple[Inventory, Building | None]  # what is drawn from, and the store it belongs to


def sources(state: WorldState, target: Villager) -> list[Source]:
    """Where a penalty, or a contract's auto-pay, is drawn from: what the target carries, the
    stores they own, then the other stores they may use through their partner (communal stores
    are no one's to fine), each by id."""
    stores = [
        b
        for _, b in sorted(state.buildings.items())
        if b.complete and b.ownership.kind != COMMUNAL and may_use(target, b, state)
    ]
    own = [b for b in stores if target.id in b.ownership.owners]
    household = [b for b in stores if target.id not in b.ownership.owners]
    return [(target.inventory, None), *((b.storage, b) for b in [*own, *household])]


def draw(
    state: WorldState, drawn_from: list[Source], item: str, qty: int
) -> tuple[int, list[Tool]]:
    """Remove up to `qty` of `item` from `drawn_from` in order; return how many and any tools.
    A store's owners are told the loss is explained (REQ-SOC-023)."""
    taken, tools = 0, []
    for source, store in drawn_from:
        count = min(qty - taken, source.count(item))
        if count:
            tools += source.remove(item, count)
            taken += count
            if store is not None:
                inspection.shifted(state, store, item, -count)
    return taken, tools


def _deliver(
    ctx: Context,
    state: WorldState,
    beneficiary: str,
    victim: str | None,
    item: str,
    qty: int,
    tools: list[Tool],
) -> int:
    """Hand `qty` of `item` to the beneficiary; return how many found no place and are lost."""
    homes: list[Building] = []
    if beneficiary == "victim" and victim is not None:
        person = state.villagers[victim]
        fit = min(qty, capacity_for(ctx.registry, person.inventory, item, ctx.config.carry_limit))
        put(ctx.registry, person.inventory, item, fit, tools)
        qty -= fit
        if person.home is not None and person.home in state.buildings:
            homes = [b for b in [state.buildings[person.home]] if b.complete]
    elif beneficiary == "village":
        store = village_store(ctx, state)
        homes = [] if store is None else [store]
    for store in homes:
        fit = min(qty, room(ctx.registry, store))
        put(ctx.registry, store.storage, item, fit, tools)
        inspection.shifted(state, store, item, fit)
        qty -= fit
    return qty


def _effective(state: WorldState, penalty: Penalty, victim: str | None) -> str:
    """Who gets the items: `victim` becomes the village when there is no living victim."""
    if penalty.beneficiary == "victim" and (victim is None or victim not in state.villagers):
        return "village"
    return penalty.beneficiary


def apply_penalty(
    ctx: Context,
    state: WorldState,
    target_id: str,
    penalty: Penalty,
    law_id: str | None,
    cause: str,
    victim: str | None,
    sink: EventSink,
    *,
    office: str | None = None,
    holder: str | None = None,
) -> None:
    """Take `penalty`'s items from `target_id` (carried first, then owned stores, then a
    household store), what is there and no more, and give them to the beneficiary. Items with
    no place to go, or for the authority, leave the world (`penalty_items_removed`). A dead
    target pays nothing and the whole penalty is the shortfall. `penalty_applied` says it all;
    a use of `office` by `holder` has cause `office` and names the office, its name and the
    holder."""
    wanted = {item: qty for item, qty in sorted(penalty.items)}
    beneficiary = _effective(state, penalty, victim)
    by_office: dict[str, Any] = {}
    if office is not None:
        cause = OFFICE
        found = state.offices.get(office)
        by_office = {
            "office": office,
            "holder": holder,
            "office_name": None if found is None else found.name,
        }
    target = state.villagers.get(target_id)
    if target is None:
        sink.emit(
            "penalty_applied",
            target=target_id,
            law_id=law_id,
            kind=penalty.kind,
            items=wanted,
            applied={},
            shortfall=dict(wanted),
            beneficiary=beneficiary,
            cause=cause,
            reason="dead",
            **by_office,
        )
        return
    drawn_from = sources(state, target)
    applied: dict[str, int] = {}
    destroyed: dict[str, int] = {}
    for item, qty in wanted.items():
        taken, tools = draw(state, drawn_from, item, qty)
        if not taken:
            continue
        applied[item] = taken
        if beneficiary == "authority":
            lost = taken
        else:
            lost = _deliver(ctx, state, beneficiary, victim, item, taken, tools)
        if lost:
            destroyed[item] = lost
    sink.emit(
        "penalty_applied",
        target=target_id,
        law_id=law_id,
        kind=penalty.kind,
        items=wanted,
        applied=applied,
        shortfall={
            item: qty - applied.get(item, 0)
            for item, qty in wanted.items()
            if qty > applied.get(item, 0)
        },
        beneficiary=beneficiary,
        cause=cause,
        **by_office,
    )
    if destroyed:
        sink.emit("penalty_items_removed", target=target_id, law_id=law_id, destroyed=destroyed)
