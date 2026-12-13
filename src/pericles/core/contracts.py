"""Contracts: recurring two-party agreements, judged each period from deliveries (REQ-SOC-019).

A contract binds party `a` and party `b`, two villagers or a villager and the village (always
party `b`), to give each other items every `period_days`. Gifts and trades between the parties,
and a villager's deposits into the village store for the village, count towards the period, up
to what is owed. At each period end (`start_tick + k * period_days` days) the village pays what
it still owes from its store, then each villager party with `auto_pay` pays from what they carry
and then their household stores; each party is then `contract_fulfilled` or `contract_breached`
with its shortfall, and the next period starts afresh. Only whole periods are judged.

A contract runs to its `end_tick` (`contract_ended`), or until a villager party terminates it:
at will it ends at once; with notice it ends after the notice. One that ends within its notice
anyway (notice already given, or its own end sooner) is `ending` and refused
`already_ending`, so a notice is given at most once. A party's death ends it at once. Each
termination is `contract_terminated`, `early` when the contract would otherwise have run
longer. Judgements, terminations and ends name both `parties`, so each party can be told of them
after the contract is gone; a termination names the tick the contract ends (`end_tick`: now, or
when the notice runs out).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pericles.core import inspection
from pericles.core.buildings import Building, room, village_store
from pericles.core.context import Context, reject
from pericles.core.events import EventSink
from pericles.core.intents import Bundle, ContractTerms, Intent, TerminateContract
from pericles.core.inventory import Inventory, capacity_for, put
from pericles.core.offices import VILLAGE
from pericles.core.penalties import Source, draw, sources
from pericles.core.state import WorldState

DIALOGUE = "dialogue"  # `made_by` of a contract agreed in conversation
DIED = "died"  # `contract_terminated.reason` when a party dies


def contract_order(contract_id: str) -> tuple[int, str]:
    """`contract-2` before `contract-10`."""
    return (len(contract_id), contract_id)


@dataclass
class Contract:
    """`gives[party]` is what that party owes the other each period; `delivered[party]` what it
    has delivered in the current period, number `period` (from 1)."""

    id: str
    parties: tuple[str, str]
    gives: dict[str, dict[str, int]]
    period_days: int
    start_tick: int
    end_tick: int | None
    notice_days: int | None
    auto_pay: bool
    made_by: str
    delivered: dict[str, dict[str, int]] = field(default_factory=dict)
    period: int = 1

    def other(self, party: str) -> str:
        a, b = self.parties
        return b if party == a else a

    def owed(self, party: str) -> dict[str, int]:
        """What `party` still owes this period, by item."""
        done = self.delivered.get(party, {})
        return {
            item: qty - done.get(item, 0)
            for item, qty in sorted(self.gives[party].items())
            if done.get(item, 0) < qty
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "parties": list(self.parties),
            "gives": {p: dict(sorted(self.gives[p].items())) for p in self.parties},
            "period_days": self.period_days,
            "start_tick": self.start_tick,
            "end_tick": self.end_tick,
            "notice_days": self.notice_days,
            "auto_pay": self.auto_pay,
            "delivered": {p: dict(sorted(self.delivered.get(p, {}).items())) for p in self.parties},
            "period": self.period,
            "made_by": self.made_by,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Contract:
        a, b = (str(p) for p in data["parties"])

        def counts(by: Mapping[str, Any], party: str) -> dict[str, int]:
            return {str(item): int(qty) for item, qty in by.get(party, {}).items()}

        end = data.get("end_tick")
        notice = data.get("notice_days")
        return cls(
            id=str(data["id"]),
            parties=(a, b),
            gives={p: counts(data["gives"], p) for p in (a, b)},
            period_days=int(data["period_days"]),
            start_tick=int(data["start_tick"]),
            end_tick=None if end is None else int(end),
            notice_days=None if notice is None else int(notice),
            auto_pay=bool(data["auto_pay"]),
            made_by=str(data["made_by"]),
            delivered={p: counts(data.get("delivered", {}), p) for p in (a, b)},
            period=int(data.get("period", 1)),
        )


def _unfit(state: WorldState, party: str) -> bool:
    villager = state.villagers.get(party)
    return villager is None or not villager.adult or villager.model is None


def _bad_bundle(ctx: Context, items: Bundle) -> bool:
    names = [item for item, _ in items]
    return len(set(names)) != len(names) or any(
        item not in ctx.registry.items or qty < 1 for item, qty in items
    )


def contract_problem(
    ctx: Context, state: WorldState, a: str, b: str, terms: ContractTerms
) -> str | None:
    """The first reason `a` and `b` cannot make a contract on `terms`, or None. Each party is a
    living adult with a model; the village may only be party `b`."""
    config = ctx.config
    if _unfit(state, a) or (b != VILLAGE and _unfit(state, b)):
        return "bad_party"
    if a == b:
        return "same_party"
    if not (terms.gives or terms.gets) or _bad_bundle(ctx, terms.gives + terms.gets):
        return "bad_items"
    if not 1 <= terms.period_days <= config.max_contract_period_days:
        return "bad_period"
    duration = terms.duration_days
    # at least one period: only whole periods are judged, so a shorter one never would be
    if (
        duration is not None
        and not terms.period_days <= duration <= config.max_contract_duration_days
    ):
        return "bad_duration"
    if terms.notice_days is not None and terms.notice_days < 0:
        return "bad_notice"
    return None


def make(
    ctx: Context,
    state: WorldState,
    a: str,
    b: str,
    terms: ContractTerms,
    made_by: str,
    sink: EventSink,
) -> str | None:
    """Make `contract-<n>` between `a` and `b` on `terms`, starting now (`contract_made`);
    return a rejection reason or None."""
    problem = contract_problem(ctx, state, a, b, terms)
    if problem:
        return problem
    state.next_contract += 1
    days = ctx.config.calendar.ticks_per_day
    duration = terms.duration_days
    contract = Contract(
        id=f"contract-{state.next_contract}",
        parties=(a, b),
        gives={a: dict(terms.gives), b: dict(terms.gets)},
        period_days=terms.period_days,
        start_tick=state.tick,
        end_tick=None if duration is None else state.tick + duration * days,
        notice_days=terms.notice_days,
        auto_pay=terms.auto_pay,
        made_by=made_by,
        delivered={a: {}, b: {}},
    )
    state.contracts[contract.id] = contract
    sink.emit("contract_made", contract=contract.to_dict())
    return None


def _in_order(state: WorldState) -> list[Contract]:
    return [state.contracts[k] for k in sorted(state.contracts, key=contract_order)]


def _record(contract: Contract, party: str, items: Mapping[str, int]) -> dict[str, int]:
    """Count `items` from `party` towards what it still owes; return what counted."""
    counted: dict[str, int] = {}
    done = contract.delivered.setdefault(party, {})
    for item, owed in contract.owed(party).items():
        take = min(owed, items.get(item, 0))
        if take:
            done[item] = done.get(item, 0) + take
            counted[item] = take
    return counted


def credit(state: WorldState, giver: str, receiver: str, items: Bundle) -> None:
    """Count `items` given by `giver` to `receiver` towards their open contracts, oldest first,
    never beyond what a contract still owes this period."""
    left = dict(items)
    for contract in _in_order(state):
        if set(contract.parties) == {giver, receiver}:
            for item, qty in _record(contract, giver, left).items():
                left[item] -= qty


def credit_deposit(
    ctx: Context, state: WorldState, actor: str, building_id: str, item: str, qty: int
) -> None:
    """A deposit into the village store counts towards `actor`'s obligations to the village."""
    store = village_store(ctx, state)
    if store is not None and store.id == building_id:
        credit(state, actor, VILLAGE, ((item, qty),))


def ending(contract: Contract, tick: int, ticks_per_day: int) -> bool:
    """Whether `contract`, which has notice, ends within its notice from `tick` anyway: notice
    was given already, or it runs out sooner. At-will contracts end at once, so never are."""
    notice, end = contract.notice_days, contract.end_tick
    return notice is not None and end is not None and end <= tick + notice * ticks_per_day


def terminate(ctx: Context, state: WorldState, intent: Intent, sink: EventSink) -> None:
    """A villager party ends a contract by its terms: at will now, with notice after it."""
    assert isinstance(intent, TerminateContract)
    contract = state.contracts.get(intent.contract)
    if contract is None:
        return reject(sink, intent, "unknown_contract")
    if intent.actor not in contract.parties:
        return reject(sink, intent, "not_party")
    days = ctx.config.calendar.ticks_per_day
    if ending(contract, state.tick, days):
        return reject(sink, intent, "already_ending")
    end = state.tick
    if contract.notice_days is not None:
        end = state.tick + contract.notice_days * days
    early = contract.end_tick is None or contract.end_tick > end
    sink.emit(
        "contract_terminated",
        contract_id=contract.id,
        by=intent.actor,
        reason=intent.reason,
        early=early,
        parties=list(contract.parties),
        end_tick=end,
    )
    if contract.notice_days is None:
        del state.contracts[contract.id]
    else:
        contract.end_tick = end
    return None


def end_for_dead(state: WorldState, villager: str, sink: EventSink) -> None:
    """End every contract of `villager`, who has died, in id order."""
    for contract in _in_order(state):
        if villager in contract.parties:
            sink.emit(
                "contract_terminated",
                contract_id=contract.id,
                by=villager,
                reason=DIED,
                early=True,
                parties=list(contract.parties),
                end_tick=state.tick,
            )
            del state.contracts[contract.id]


def _period_end(ctx: Context, state: WorldState, contract: Contract) -> bool:
    served = state.tick - contract.start_tick
    period = contract.period_days * ctx.config.calendar.ticks_per_day
    return served > 0 and served % period == 0


def _payer_sources(ctx: Context, state: WorldState, party: str, receiver: str) -> list[Source]:
    """What `party` pays from: the village store, or the penalty order (carried, own stores,
    household stores) without any store `receiver` owns, so no one is paid with their own goods."""
    if party == VILLAGE:
        store = village_store(ctx, state)
        return [] if store is None else [(store.storage, store)]
    return [
        (inventory, store)
        for inventory, store in sources(state, state.villagers[party])
        if store is None or receiver not in store.ownership.owners
    ]


def _destinations(
    ctx: Context, state: WorldState, party: str, drawn: list[Source]
) -> list[tuple[Inventory, Building | None]]:
    """Where items paid to `party` go: the village store; or what the villager can carry, then
    their complete home store. A store the items are drawn from is no destination."""
    excluded = {id(store) for _, store in drawn if store is not None}
    if party == VILLAGE:
        stores = [village_store(ctx, state)]
        found: list[tuple[Inventory, Building | None]] = []
    else:
        villager = state.villagers[party]
        home = None if villager.home is None else state.buildings.get(villager.home)
        stores = [home if home is not None and home.complete else None]
        found = [(villager.inventory, None)]
    found += [(s.storage, s) for s in stores if s is not None and id(s) not in excluded]
    return found


def _space(ctx: Context, inventory: Inventory, store: Building | None, item: str) -> int:
    if store is None:
        return capacity_for(ctx.registry, inventory, item, ctx.config.carry_limit)
    return room(ctx.registry, store)


def _auto_pay(
    ctx: Context, state: WorldState, contract: Contract, payer: str, sink: EventSink
) -> None:
    """Move what `payer` still owes, what it has and what fits, to the other party."""
    receiver = contract.other(payer)
    drawn = _payer_sources(ctx, state, payer, receiver)
    places = _destinations(ctx, state, receiver, drawn)
    paid: dict[str, int] = {}
    for item, owed in contract.owed(payer).items():
        held = sum(inventory.count(item) for inventory, _ in drawn)
        space = sum(_space(ctx, inventory, store, item) for inventory, store in places)
        taken, tools = draw(state, drawn, item, min(owed, held, space))
        if not taken:
            continue
        paid[item] = taken
        left = taken
        for inventory, store in places:
            fit = min(left, _space(ctx, inventory, store, item))
            put(ctx.registry, inventory, item, fit, tools)
            if store is not None and fit:
                inspection.shifted(state, store, item, fit)
            left -= fit
    if paid:
        _record(contract, payer, paid)
        sink.emit("contract_paid", contract_id=contract.id, party=payer, items=paid)


def _judge(contract: Contract, sink: EventSink) -> None:
    for party in contract.parties:
        shortfall = contract.owed(party)
        if not shortfall:
            sink.emit(
                "contract_fulfilled",
                contract_id=contract.id,
                party=party,
                period=contract.period,
                parties=list(contract.parties),
            )
        else:
            sink.emit(
                "contract_breached",
                contract_id=contract.id,
                party=party,
                period=contract.period,
                owed=dict(sorted(contract.gives[party].items())),
                delivered=dict(sorted(contract.delivered.get(party, {}).items())),
                shortfall=shortfall,
                parties=list(contract.parties),
            )
    contract.delivered = {party: {} for party in contract.parties}
    contract.period += 1


def settle(ctx: Context, state: WorldState, sink: EventSink) -> None:
    """Close the periods that end now: the village pays first, then villagers with `auto_pay`;
    each party is judged. Then end the contracts whose time is up."""
    due = [c for c in _in_order(state) if _period_end(ctx, state, c)]
    for contract in due:
        if contract.parties[1] == VILLAGE:
            _auto_pay(ctx, state, contract, VILLAGE, sink)
    for contract in due:
        if contract.auto_pay:
            for party in contract.parties:
                if party != VILLAGE:
                    _auto_pay(ctx, state, contract, party, sink)
    for contract in due:
        _judge(contract, sink)
    for contract in _in_order(state):
        if contract.end_tick is not None and state.tick >= contract.end_tick:
            sink.emit("contract_ended", contract_id=contract.id, parties=list(contract.parties))
            del state.contracts[contract.id]
