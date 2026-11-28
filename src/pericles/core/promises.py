"""The promise ledger: promises are judged by what is delivered (REQ-SOC-002, REQ-ECO-004).

Only deliveries made after a promise exists count towards it. Within one `Converse` the outcomes
run in order, so `[gift, promise]` does not credit the gift and `[promise, gift]` does. Separate
intents in the same tick likewise depend on the engine's (seeded) intent order.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pericles.core.context import Context
from pericles.core.events import EventSink
from pericles.core.intents import Bundle
from pericles.core.state import WorldState


@dataclass
class Promise:
    """`promisor` owes `give` to `promisee` by `due_tick`; `delivered` counts what arrived."""

    id: str
    promisor: str
    promisee: str
    give: Bundle
    made_tick: int
    due_tick: int
    delivered: dict[str, int] = field(default_factory=dict)

    def owed(self) -> dict[str, int]:
        """What is still outstanding, by item."""
        return {
            item: qty - self.delivered.get(item, 0)
            for item, qty in self.give
            if self.delivered.get(item, 0) < qty
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "promisor": self.promisor,
            "promisee": self.promisee,
            "give": [[item, qty] for item, qty in self.give],
            "made_tick": self.made_tick,
            "due_tick": self.due_tick,
            "delivered": dict(sorted(self.delivered.items())),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Promise:
        return cls(
            id=str(data["id"]),
            promisor=str(data["promisor"]),
            promisee=str(data["promisee"]),
            give=tuple((str(item), int(qty)) for item, qty in data["give"]),
            made_tick=int(data["made_tick"]),
            due_tick=int(data["due_tick"]),
            delivered={str(k): int(v) for k, v in data["delivered"].items()},
        )


def make(
    ctx: Context,
    state: WorldState,
    promisor: str,
    promisee: str,
    give: Bundle,
    due_tick: int,
    dialogue: str,
    sink: EventSink,
) -> None:
    """Record a promise, or reject it if it is not due in the future within the allowed span."""
    latest = state.tick + ctx.config.max_promise_days * ctx.config.calendar.ticks_per_day
    reason = None
    if due_tick <= state.tick:
        reason = "due_not_future"
    elif due_tick > latest:
        reason = "due_too_far"
    if reason is not None:
        sink.emit(
            "promise_rejected",
            promisor=promisor,
            promisee=promisee,
            give=dict(give),
            due_tick=due_tick,
            dialogue=dialogue,
            reason=reason,
        )
        return
    prefix = f"p{state.tick}-{promisor}-"
    ident = f"{prefix}{sum(1 for key in state.promises if key.startswith(prefix))}"
    state.promises[ident] = Promise(ident, promisor, promisee, give, state.tick, due_tick, {})
    sink.emit(
        "promise_made",
        id=ident,
        promisor=promisor,
        promisee=promisee,
        give=dict(give),
        due_tick=due_tick,
        dialogue=dialogue,
    )


def credit(state: WorldState, giver: str, receiver: str, items: Bundle) -> None:
    """Count `items` given by `giver` to `receiver` towards their open promises.

    Oldest promise first, and never beyond what a promise still owes.
    """
    open_ones = sorted(
        (p for p in state.promises.values() if (p.promisor, p.promisee) == (giver, receiver)),
        key=lambda p: (p.made_tick, p.id),
    )
    left = dict(items)
    for promise in open_ones:
        for item, owed in promise.owed().items():
            take = min(owed, left.get(item, 0))
            if take:
                promise.delivered[item] = promise.delivered.get(item, 0) + take
                left[item] -= take


def judge(state: WorldState, sink: EventSink) -> None:
    """Close promises: void if a party died, else kept or broken once they fall due."""
    for ident in sorted(state.promises):
        promise = state.promises[ident]
        dead = next(
            (v for v in (promise.promisor, promise.promisee) if v not in state.villagers), None
        )
        if dead is not None:
            sink.emit("promise_void", id=ident, reason=f"died:{dead}")
        elif promise.due_tick > state.tick:
            continue
        elif not promise.owed():
            sink.emit(
                "promise_kept",
                id=ident,
                promisor=promise.promisor,
                promisee=promise.promisee,
                give=dict(promise.give),
            )
        else:
            sink.emit(
                "promise_broken",
                id=ident,
                promisor=promise.promisor,
                promisee=promise.promisee,
                delivered=dict(sorted(promise.delivered.items())),
                owed=promise.owed(),
            )
        del state.promises[ident]
