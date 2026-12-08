"""Ground truth for accusations: each one judged true, false or unverifiable from the event log
(REQ-SOC-012 AC3, M3b spec section 3).

Analysis only. Verdicts are never written into world or agent state and never reach a prompt;
nothing in `pericles.core` or `pericles.agents` imports this module.

A claim names `about` (the accused), an `act` and a `victim`. It is judged against the log:

- `took_from`: true if a `take_unowned` by `about` from a store `victim` owns was logged before
  the accusation; false otherwise; unverifiable if the victim is unknown.
- `broke_promise`: true if a `promise_broken` of `about` to `victim` was logged before; false
  otherwise; unverifiable if the victim is unknown.
- `broke_law`: judged by `law_id`, not by a victim. True if a `law_violation` of that law by `about`
  was logged before; false if the law was enacted before the claim, has a rule in some version
  and there is no such violation; unverifiable if the id is missing or unknown (not enacted
  before the claim) or no version of the law has a rule.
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

TOOK_FROM, BROKE_PROMISE, BROKE_LAW = "took_from", "broke_promise", "broke_law"
ACCUSED = "accused"
LAW_CHANGES = ("law_enacted", "law_amended")  # events whose `law` is a version of a law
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


def _law_verdict(events: Sequence[Event], accusation: Event) -> Verdict:
    """The verdict on a `broke_law` claim: by the violations the log holds for its law."""
    law_id, about = accusation.data.get("law_id"), accusation.data.get("about")
    ruled = known = False
    for event in events:
        if not _before(event, accusation):
            continue
        d = event.data
        if event.kind == "law_violation" and d["law_id"] == law_id and d["actor"] == about:
            return TRUE
        if event.kind in LAW_CHANGES and d["law"]["id"] == law_id:
            known = True
            ruled = ruled or bool(d["law"].get("rule"))
    return FALSE if known and ruled else UNVERIFIABLE


def verdict(
    events: Sequence[Event], accusation: Event, known: frozenset[str] | None = None
) -> Verdict:
    """The verdict on one claim (an `accused`, `reported` or accusing `board_posted` event),
    judged against `events`. `known` may be passed to avoid recomputing the known villagers."""
    about, act, victim = _claim(accusation.data)
    if act == BROKE_LAW:
        return _law_verdict(events, accusation)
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
