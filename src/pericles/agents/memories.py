"""Memories villagers form of notable events (ADR-0019 §1)."""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pericles.agents.config import (
    MAX_IMPORTANCE,
    MINUTES_PER_HOUR,
    AgentConfig,
    day_and_year,
)
from pericles.core.buildings import COMMUNAL, Building
from pericles.core.calendar import Calendar
from pericles.core.events import Event
from pericles.core.offices import VILLAGE
from pericles.core.state import WorldState
from pericles.llm.types import EmbedRequest, Vector

if TYPE_CHECKING:
    from pericles.agents.social import Social

Embed = Callable[[Sequence[EmbedRequest]], list[Vector]]

SOURCES = ("witnessed", "reflection", "hearsay")
WITNESSED_KINDS = ("item_taken", "item_deposited", "work_done", "delivered")


@dataclass(frozen=True)
class MemoryItem:
    tick: int
    text: str
    importance: int
    about: tuple[str, ...]  # sorted villager ids
    source: str
    chain: tuple[str, ...] = ()  # hearsay: who told whom, the teller first (REQ-SOC-012)
    claim: tuple[str, str | None] | None = None  # hearsay: (act, victim)
    law_id: str | None = None  # hearsay: the law a `broke_law` claim names
    # The event kind a memory was made from, when its provenance matters: `assembly_report` for
    # an attendee's memory of the report. Only the code turning that event into memories sets
    # it, never text a villager wrote; a memory without it (and every older snapshot) is not one.
    kind: str | None = None

    def sort_key(self) -> tuple[int, str, str, int, tuple[str, ...]]:
        """Chronological, ties by text, then the rest, so a list's order is fully determined."""
        return (self.tick, self.text, self.source, self.importance, self.about)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "tick": self.tick,
            "text": self.text,
            "importance": self.importance,
            "about": list(self.about),
            "source": self.source,
        }
        if self.chain:
            data["chain"] = list(self.chain)
        if self.claim is not None:
            data["claim"] = list(self.claim)
        if self.law_id is not None:
            data["law_id"] = self.law_id
        if self.kind is not None:
            data["kind"] = self.kind
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> MemoryItem:
        return cls(
            tick=int(data["tick"]),
            text=str(data["text"]),
            importance=int(data["importance"]),
            about=tuple(str(a) for a in data["about"]),
            source=str(data["source"]),
            chain=tuple(str(c) for c in data.get("chain", ())),
            claim=_claim(data.get("claim")),
            law_id=None if data.get("law_id") is None else str(data["law_id"]),
            kind=None if data.get("kind") is None else str(data["kind"]),
        )


def _claim(raw: Sequence[Any] | None) -> tuple[str, str | None] | None:
    if raw is None:
        return None
    return str(raw[0]), None if raw[1] is None else str(raw[1])


def claim_text(act: str, victim: str | None, law_id: str | None = None) -> str:
    """What the accused is said to have done, for a hearsay memory; `victim` is how the
    listener would name them, `law_id` the law a `broke_law` claim names."""
    if act == "broke_law":
        broke = f"broke the law {law_id}" if law_id else "broke a law"
        return f"{broke}, to the harm of {victim}" if victim else broke
    if act == "took_from":
        return f"took something from {victim}" if victim else "took something"
    if act == "broke_promise":
        return f"broke a promise to {victim}" if victim else "broke a promise"
    return f"wronged {victim}" if victim else "did wrong"


def _pair(data: Mapping[str, Any]) -> list[str]:
    return [str(v) for v in data["villagers"]]


def bundle(items: Mapping[str, int]) -> str:
    """ "6 berries and 2 wood": quantities by item, sorted by item."""
    parts = [f"{qty} {item}" for item, qty in sorted(items.items())]
    *rest, last = parts or [""]
    return f"{', '.join(rest)} and {last}" if rest else last


def _text(
    event: Event, n: Mapping[str, str], calendar: Calendar | None
) -> tuple[str, tuple[str, ...]] | None:
    """(text, villager ids involved) for a notable event; ids are not yet sorted."""
    d = event.data

    def name(key: str) -> str:
        vid = str(d[key])
        return n.get(vid, vid)

    kind = event.kind
    if kind == "died":
        return f"{name('villager')} died ({d['cause']}).", (str(d["villager"]),)
    if kind == "born":
        text = f"{name('child')} was born to {name('mother')} and {name('father')}."
        return text, (str(d["child"]), str(d["mother"]), str(d["father"]))
    if kind == "couple_formed":
        a, b = _pair(d)
        return f"{n.get(a, a)} and {n.get(b, b)} became partners.", (a, b)
    if kind in ("couple_proposed", "couple_proposal_expired"):
        who = (str(d["actor"]), str(d["target"]))
        if kind == "couple_proposed":
            return f"{name('actor')} asked {name('target')} to be partners.", who
        return f"{name('target')} did not answer {name('actor')}'s proposal.", who
    if kind == "conceived":
        text = f"{name('mother')} is expecting a child with {name('father')}."
        return text, (str(d["mother"]), str(d["father"]))
    if kind == "pregnancy_lost":
        text = f"{name('mother')} lost the child she was expecting with {name('father')}."
        return text, (str(d["mother"]), str(d["father"]))
    if kind == "came_of_age":
        return f"{name('villager')} came of age.", (str(d["villager"]),)
    if kind == "building_completed":
        return f"A {d['kind']} was finished.", ()
    if kind == "technology_learned":
        return f"{name('actor')} learned {d['technology']}.", (str(d["actor"]),)
    if kind == "moved_in":
        return f"{name('actor')} moved into a house.", (str(d["actor"]),)
    if kind == "inherited":
        text = f"{name('to')} inherited {d['qty']} {d['item']} from {name('from')}."
        return text, (str(d["from"]), str(d["to"]))
    if kind == "need_critical":
        return f"{name('actor')}'s {d['need']} became critical.", (str(d["actor"]),)
    if kind == "tool_broken":
        return f"{name('actor')}'s {d['item']} broke.", (str(d["actor"]),)
    return _exchange_text(event, name, calendar)


def _exchange_text(
    event: Event, name: Callable[[str], str], calendar: Calendar | None
) -> tuple[str, tuple[str, ...]] | None:
    """The notable kinds of dialogue and exchange (ADR-0020)."""
    d = event.data
    kind = event.kind
    if kind == "trade_executed":
        text = (
            f"{name('a')} traded {bundle(d['a_gives'])} for {name('b')}'s {bundle(d['b_gives'])}."
        )
        return text, (str(d["a"]), str(d["b"]))
    if kind == "gift":
        text = f"{name('giver')} gave {name('receiver')} {bundle(d['items'])}."
        return text, (str(d["giver"]), str(d["receiver"]))
    promise = (str(d.get("promisor")), str(d.get("promisee")))
    if kind == "promise_made":
        if calendar is None:
            raise ValueError("promise_made needs the calendar to say when it falls due")
        day, year = day_and_year(calendar, int(d["due_tick"]))
        text = (
            f"{name('promisor')} promised {name('promisee')} {bundle(d['give'])} "
            f"by day {day} of year {year}."
        )
        return text, promise
    if kind == "promise_kept":
        text = (
            f"{name('promisor')} kept the promise to give {name('promisee')} {bundle(d['give'])}."
        )
        return text, promise
    if kind == "promise_broken":
        give = {
            i: d["delivered"].get(i, 0) + d["owed"].get(i, 0) for i in {*d["delivered"], *d["owed"]}
        }
        text = (
            f"{name('promisor')} broke the promise to give {name('promisee')} {bundle(give)}; "
            f"{bundle(d['delivered']) or 'nothing'} came."
        )
        return text, promise
    if kind in ("lesson_started", "taught"):
        who = (str(d["teacher"]), str(d["learner"]))
        if kind == "taught":
            return f"{name('learner')} learned {d['knowledge']} from {name('teacher')}.", who
        return f"{name('teacher')} began teaching {name('learner')} {d['knowledge']}.", who
    if kind == "intervened":
        who = (str(d["actor"]), str(d["target"]))
        return f"{name('actor')} stopped {name('target')}'s {d['work']} of {d['ident']}.", who
    if kind in ("help_refused", "dialogue_declined"):
        who = (str(d["actor"]), str(d["target"]))
        if kind == "help_refused":
            return f"{name('actor')} refused to help {name('target')}: {d['reason']}", who
        return f"{name('actor')} would not talk with {name('target')}.", who
    if kind == "trade_refused":
        text = f"{name('actor')} refused to trade with you: {d['reason']}"
        return text, (str(d["actor"]), str(d["target"]))
    if kind == "penalty_applied":
        return _penalty_text(d, name), (str(d["target"]),)
    if kind == "detained":
        building = str(d["building_kind"]).replace("_", " ")
        text = (
            f"{name('by')}, as {d['office_name']}, detained you in the {building} "
            f"for {float(d['hours']):g} h: '{d['reason']}'."
        )
        return text, (str(d["target"]), str(d["by"]))
    if kind == "tax_collected":
        return _tax_text(event, name)
    return _office_text(event)


def _tax_text(event: Event, name: Callable[[str], str]) -> tuple[str, tuple[str, ...]] | None:
    """What the payer, and an office holder who received it, remember of a tax taken. A
    collection that moved nothing is not remembered: nothing was seen to be taken."""
    d = event.data
    if int(d["qty"]) == 0:
        return None
    paid = f"{name('payer')} paid {d['qty']} {d['item']} in tax under {d['law_id']}"
    if d["beneficiary"] == "office":
        return f"{paid} to {name('to')}.", (str(d["payer"]), str(d["to"]))
    return f"{paid} to the village.", (str(d["payer"]),)


VACATED = {
    "removed": "removed",
    "term_end": "term ended",
    "resigned": "resigned",
    "died": "died",
    "abolished": "office abolished",
}


def _office_text(event: Event) -> tuple[str, tuple[str, ...]] | None:
    """What the villager concerned remembers of their own seat, its end and short pay."""
    d = event.data
    kind = event.kind
    if kind not in ("office_seated", "office_vacated", "office_pay_short"):
        return None
    office = f"{d['office_id']} {d['office_name']}"
    if kind == "office_seated":
        return f"You were elected {office}.", (str(d["villager"]),)
    if kind == "office_vacated":
        why = VACATED.get(str(d["reason"]), str(d["reason"]))
        return f"You left {office} ({why}).", (str(d["villager"]),)
    paid = sum(d["paid"].values())
    short = sum(d["shortfall"].values())
    text = f"You were paid {paid} of {bundle(d['owed'])} for {office} ({short} short)."
    return text, (str(d["holder"]),)


CONTRACT_KINDS = (
    "contract_made",
    "contract_fulfilled",
    "contract_breached",
    "contract_terminated",
    "contract_ended",
)
VILLAGE_NAME = "the village"  # how a villager names the village as a contract party
CONTRACT_DIED = "died"  # `contract_terminated.reason` when a party dies (core.contracts.DIED)


def contract_memories(
    event: Event, names: Mapping[str, str], calendar: Calendar
) -> list[tuple[str, str, tuple[str, ...]]]:
    """`(party, text, about)` for each villager party of a contract event, in party order, each
    in their own words; the village remembers nothing. A party who died is not told. Notice
    given is not an end: it is remembered with the day the contract ends, and the end itself
    (`contract_ended`) is remembered too."""
    ticks_per_day = calendar.ticks_per_day
    kind, d = event.kind, event.data
    if kind not in CONTRACT_KINDS:
        return []
    record = d["contract"] if kind == "contract_made" else d
    parties = [str(p) for p in record["parties"]]
    cid = str(record["id"] if kind == "contract_made" else d["contract_id"])
    about = tuple(sorted(p for p in parties if p != VILLAGE))

    def name(party: str) -> str:
        return VILLAGE_NAME if party == VILLAGE else names.get(party, party)

    out: list[tuple[str, str, tuple[str, ...]]] = []
    for me in parties:
        if me == VILLAGE:
            continue
        other = parties[1] if me == parties[0] else parties[0]
        them = name(other)
        if kind == "contract_made":
            text = (
                f"You agreed with {them}: {_contract_deal(record, me, other, them, ticks_per_day)}."
            )
        elif kind in ("contract_fulfilled", "contract_breached"):
            who = "you" if d["party"] == me else name(str(d["party"]))
            done = (
                "kept it"
                if kind == "contract_fulfilled"
                else f"fell {bundle(d['shortfall'])} short"
            )
            text = f"{cid} with {them}: {who} {done} this period."
        elif kind == "contract_ended":
            text = f"{cid} with {them} has ended."
        elif d["by"] == me and d["reason"] == CONTRACT_DIED:
            continue
        elif d["reason"] == CONTRACT_DIED:
            text = f"{cid} with {them} ended: {them} died."
        else:
            text = _termination_text(d, cid, them, d["by"] == me, event.tick, calendar)
        out.append((me, text, about))
    return out


def _termination_text(
    d: Mapping[str, Any], cid: str, them: str, mine: bool, tick: int, calendar: Calendar
) -> str:
    """At will, the contract ends now; with notice, it still binds until its `end_tick`."""
    early = " early" if d["early"] else ""
    reason = _flat(d["reason"])
    end = int(d["end_tick"])
    if end <= tick:
        return (
            f"You ended {cid} with {them}{early}: {reason}."
            if mine
            else (f"{them} ended {cid}{early}: {reason}.")
        )
    day, year = day_and_year(calendar, end)
    who = (
        f"You gave notice to end {cid} with {them}" if mine else f"{them} gave notice to end {cid}"
    )
    return f"{who}{early}: {reason}. It binds until day {day} of year {year}."


def _flat(text: object) -> str:
    """`text` on one line: a stated reason cannot start a new line of a prompt."""
    return " ".join(str(text).split())


def _contract_deal(
    record: Mapping[str, Any], me: str, other: str, them: str, ticks_per_day: int
) -> str:
    """ "you give 2 berries, Ada gives 1 wood, every 2 days for 10 days" """
    gives = record["gives"]
    mine = bundle(gives[me]) or "nothing"
    theirs = bundle(gives[other]) or "nothing"
    end = record["end_tick"]
    length = (
        ", with no end"
        if end is None
        else f" for {(int(end) - int(record['start_tick'])) // ticks_per_day} days"
    )
    return f"you give {mine}, {them} gives {theirs}, every {record['period_days']} days{length}"


def report_text(report: Mapping[str, Any], names: Mapping[str, str]) -> str:
    """An assembly report in words, from the fields of its `assembly_report` event: "the village
    store holds 40 berries; 3 of 8 adults hungry; 2 losses reported (5 berries); offices: Guard
    (Bram); laws: law-1." Holders are named by `names`."""
    store = report["store"]
    if store is None:
        held = "there is no village store"
    elif not store["items"]:
        held = "the village store is empty"
    else:
        held = f"the village store holds {bundle(store['items'])}"
    losses = report["losses"]
    count = int(losses["count"])
    if count == 0:
        lost = "no losses reported"
    else:
        what = f" ({bundle(losses['items'])})" if losses["items"] else ""
        lost = f"{count} {'loss' if count == 1 else 'losses'} reported{what}"
    seats = [
        f"{o['name']} ({' and '.join(names.get(h, h) for h in o['holders']) or 'vacant'})"
        for o in report["offices"]
    ]
    laws = [str(law["id"]) for law in report["laws"]]
    parts = (
        held,
        f"{report['hungry']} of {report['adults']} adults hungry",
        lost,
        f"offices: {', '.join(seats)}" if seats else "no offices",
        f"laws: {', '.join(laws)}" if laws else "no laws",
    )
    return "; ".join(parts) + "."


def outcome_text(event: Event, assemblies: Collection[str]) -> tuple[str, str] | None:
    """`(meeting, text)` for what a meeting's passed item made, as its attendees remember it:
    a goal set or a project site placed. `assemblies` are the meetings that are assemblies."""
    d = event.data
    if event.kind == "goal_set":
        meeting = str(d["goal"]["meeting"])
    elif event.kind == "project_placed":
        meeting = str(d["meeting"])
    else:
        return None
    body = "The assembly" if meeting in assemblies else "The meeting"
    if event.kind == "goal_set":
        goal = d["goal"]
        return meeting, f"{body} {meeting} set the village goal {goal['id']}: {goal['text']}"
    x, y = d["origin"]
    return meeting, f"{body} {meeting} placed a {d['kind']} site ({d['building']}) at {x},{y}."


def _penalty_text(d: Mapping[str, Any], name: Callable[[str], str]) -> str:
    """What the penalised villager remembers: what was taken and why, never the ground truth."""
    items = bundle(d["items"])
    text = f"You were fined {items}" if d["kind"] == "fine" else f"You had {items} confiscated"
    if d["cause"] == "trial":
        text += " by the meeting's verdict"
    elif d["cause"] == "office" and d.get("holder") is not None:
        office = d.get("office_name") or d.get("office")
        text += f" by {name('holder')} as {office}"
    elif d.get("law_id") is not None:
        text += f" under {d['law_id']}"
    short = {item: qty for item, qty in d["shortfall"].items() if qty}
    return text + (f" ({bundle(short)} short)." if short else ".")


def notable(
    event: Event, names: Mapping[str, str], *, calendar: Calendar | None = None
) -> tuple[str, tuple[str, ...]] | None:
    """`(text, about)` if `event` is worth remembering, else None. `about` is sorted ids."""
    found = _text(event, names, calendar)
    if found is None:
        return None
    text, about = found
    return text, tuple(sorted(set(about)))


def _clock(calendar: Calendar, tick: int) -> str:
    """ "day 2 08:10": the day of the year and the time of day of `tick`."""
    day, _ = day_and_year(calendar, tick)
    minute = calendar.time_of(tick).minute_of_day
    return f"day {day} {minute // MINUTES_PER_HOUR:02d}:{minute % MINUTES_PER_HOUR:02d}"


def discovered(event: Event, state: WorldState, calendar: Calendar) -> tuple[str, str] | None:
    """`(owner, text)` for a `loss_discovered` event: what is missing and when it went, and
    nothing about who took it (REQ-SOC-023 AC1; the world does not know either)."""
    if event.kind != "loss_discovered":
        return None
    d = event.data
    building = state.buildings.get(str(d["store"]))
    store = building.kind if building is not None else "store"
    window = (
        f"{_clock(calendar, int(d['since_tick']))} and {_clock(calendar, int(d['until_tick']))}"
    )
    text = f"{bundle(d['items'])} missing from your {store}, sometime between {window}."
    return str(d["owner"]), text


def store_name(building: Building, names: Mapping[str, str]) -> str:
    """The store as named in a memory, from its ownership: whose it is, and what kind."""
    ownership = building.ownership
    if ownership.kind == COMMUNAL:
        return f"the communal {building.kind}"
    owners = " and ".join(names.get(o, o) for o in ownership.owners)
    return f"{owners}'s {building.kind}"


def witnessed(event: Event, names: Mapping[str, str], state: WorldState) -> tuple[str, str] | None:
    """`(text, actor)` for a routine act that bystanders remember, else None (SOC-011)."""
    d = event.data
    kind = event.kind
    if kind not in WITNESSED_KINDS:
        return None
    actor = str(d["actor"])
    who = names.get(actor, actor)
    if kind == "work_done":
        return f"{who} finished {d['ident']}.", actor
    building = state.buildings.get(str(d["building"]))
    if building is None:
        return None
    if kind == "delivered":
        return f"{who} brought {d['qty']} {d['item']} to the {building.kind} site.", actor
    store = store_name(building, names)
    amount = f"{d['qty']} {d['item']}"
    if kind == "item_taken":
        return f"{who} took {amount} from {store}.", actor
    return f"{who} put {amount} into {store}.", actor


class MemoryStore:
    """Each villager's memories, oldest first (`MemoryItem.sort_key` order)."""

    def __init__(self) -> None:
        self.items: dict[str, list[MemoryItem]] = {}

    def add(self, vid: str, item: MemoryItem, cap: int) -> None:
        """Add `item`; past `cap`, drop the least important, then the oldest, then by text."""
        held = self.items.setdefault(vid, [])
        held.append(item)
        held.sort(key=MemoryItem.sort_key)
        if len(held) > cap:
            held.remove(min(held, key=lambda m: (m.importance, m.tick, m.text)))

    def of(self, vid: str) -> list[MemoryItem]:
        return list(self.items.get(vid, ()))

    def prune(self, alive: Collection[str]) -> None:
        """Forget the memories of the dead; the living keep what they remember of them."""
        self.items = {vid: held for vid, held in self.items.items() if vid in alive}

    def to_dict(self) -> dict[str, Any]:
        return {vid: [m.to_dict() for m in self.items[vid]] for vid in sorted(self.items)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> MemoryStore:
        store = cls()
        store.items = {
            str(vid): sorted((MemoryItem.from_dict(m) for m in held), key=MemoryItem.sort_key)
            for vid, held in data.items()
        }
        return store


def _cosine(a: Vector, b: Vector) -> float | None:
    """Cosine similarity, or None if either vector is zero or they differ in length."""
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0 or len(a) != len(b):
        return None
    dot: float = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (na * nb)


def score(
    item: MemoryItem,
    tick: int,
    query: Vector | None,
    vector: Vector | None,
    involved: frozenset[str],
    config: AgentConfig,
    ticks_per_hour: int,
) -> float:
    """How strongly `item` comes to mind now (ADR-0019 §2)."""
    recency: float = config.memory_recency_decay_per_hour ** ((tick - item.tick) / ticks_per_hour)
    importance = item.importance / MAX_IMPORTANCE
    cosine = _cosine(query, vector) if query and vector else None
    relevance = 0.0 if cosine is None else (cosine + 1) / 2
    boost = config.memory_reputation_boost if involved.intersection(item.about) else 0.0
    return (
        config.memory_w_recency * recency
        + config.memory_w_importance * importance
        + config.memory_w_relevance * relevance
        + boost
    )


def recall(
    social: Social,
    vid: str,
    tick: int,
    query: Vector | None,
    involved: frozenset[str],
    config: AgentConfig,
    ticks_per_hour: int,
) -> list[MemoryItem]:
    """The `memory_top_k` best memories of `vid`: score, then newest, then text."""
    scored = [
        (score(m, tick, query, social.vectors.get(m.text), involved, config, ticks_per_hour), m)
        for m in social.memories.of(vid)
    ]
    scored.sort(key=lambda sm: (-sm[0], -sm[1].tick, sm[1].text))
    return [m for _, m in scored[: config.memory_top_k]]
