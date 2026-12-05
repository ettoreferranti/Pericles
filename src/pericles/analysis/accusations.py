"""Ground truth for accusations: each one judged true, false or unverifiable from the event log
(REQ-SOC-012 AC3, M3b spec section 3).

Analysis only. Verdicts are never written into world or agent state and never reach a prompt;
nothing in `pericles.core` or `pericles.agents` imports this module.

A claim names `about` (the accused), an `act` and a `victim`. It is judged against the log:

- `took_from`: true if a `take_unowned` by `about` from a store `victim` owns was logged before
  the accusation; false otherwise; unverifiable if the victim is unknown.
- `broke_promise`: true if a `promise_broken` of `about` to `victim` was logged before; false
  otherwise; unverifiable if the victim is unknown.
- `other` (or no act): always unverifiable.

"Before" is by log order (tick, then sequence number), so a theft and an accusation in the same
tick count in the order they were logged. A victim is "known" when the log names that villager
anywhere as a party to an event (`VILLAGER_KEYS`), so an invented id is unverifiable, not false.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

from pericles.core.events import Event

Verdict = Literal["true", "false", "unverifiable"]
TRUE: Verdict = "true"
FALSE: Verdict = "false"
UNVERIFIABLE: Verdict = "unverifiable"

TOOK_FROM, BROKE_PROMISE = "took_from", "broke_promise"
ACCUSED = "accused"
# Event data keys whose value is a villager id (or a list of them): how a villager becomes "known".
VILLAGER_KEYS = (
    "actor",
    "target",
    "owner",
    "owners",
    "villager",
    "promisor",
    "promisee",
    "giver",
    "receiver",
    "listener",
    "mother",
    "father",
    "child",
    "villagers",
)


def known_villagers(events: Sequence[Event]) -> frozenset[str]:
    """Every id the log names as a party to some event."""
    found: set[str] = set()
    for event in events:
        for key in VILLAGER_KEYS:
            value = event.data.get(key)
            if isinstance(value, str):
                found.add(value)
            elif isinstance(value, list | tuple):
                found.update(v for v in value if isinstance(v, str))
    return frozenset(found)


def _before(event: Event, accusation: Event) -> bool:
    return (event.tick, event.seq) < (accusation.tick, accusation.seq)


def _claim(data: Any) -> tuple[Any, Any, Any]:
    return data.get("about"), data.get("act"), data.get("victim")


def verdict(
    events: Sequence[Event], accusation: Event, known: frozenset[str] | None = None
) -> Verdict:
    """The verdict on one claim (an `accused`, `reported` or accusing `board_posted` event),
    judged against `events`. `known` may be passed to avoid recomputing the known villagers."""
    about, act, victim = _claim(accusation.data)
    if act not in (TOOK_FROM, BROKE_PROMISE):
        return UNVERIFIABLE
    if victim is None or victim not in (known_villagers(events) if known is None else known):
        return UNVERIFIABLE
    for event in events:
        if not _before(event, accusation):
            continue
        d = event.data
        if act == TOOK_FROM:
            if event.kind == "take_unowned" and d["actor"] == about and victim in d["owners"]:
                return TRUE
        elif event.kind == "promise_broken" and d["promisor"] == about and d["promisee"] == victim:
            return TRUE
    return FALSE


def accusations(events: Sequence[Event]) -> list[tuple[Event, str]]:
    """Every `accused` event, in log order, with its verdict."""
    known = known_villagers(events)
    return [(e, verdict(events, e, known)) for e in events if e.kind == ACCUSED]
