"""Villager pages: who each villager is, and how they changed over the run (REQ-EXP-009, ADR-0022).

Built from the daily snapshots (`world.villagers`, `world.dead`, `agents.social`) and the
events. Snapshots are taken once a day, so per-day values are start-of-day values. Missing
snapshot sections leave the matching page section empty; nothing here raises on old runs.
Day indexes are 0-based like `Day.index`; sentences count days from 1.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pericles.analysis.accusations import FALSE, TRUE, UNVERIFIABLE, known_villagers
from pericles.analysis.chronicle.common import Day, StoryLine
from pericles.analysis.chronicle.load import RunRecord
from pericles.analysis.chronicle.story import claim_verdict

DIED_KIND = "died"
UNKNOWN_CAUSE = "unknown cause"
ADULT_FLAG = "adult"  # snapshot villager field; the engine records no elder stage
ADULT_STAGE, CHILD_STAGE = "adult", "child"


@dataclass(frozen=True)
class Opinion:
    of: str  # villager id
    trust: float
    note: str


@dataclass(frozen=True)
class Memory:
    tick: int
    text: str
    importance: int
    source: str


@dataclass(frozen=True)
class Verdicts:
    """Accusations judged true, false or unverifiable: analysis, never villager knowledge."""

    true: int = 0
    false: int = 0
    unverifiable: int = 0

    @property
    def total(self) -> int:
        return self.true + self.false + self.unverifiable


@dataclass(frozen=True)
class VillagerPage:
    id: str
    name: str
    sex: str | None
    traits: tuple[str, ...]
    model: str | None  # backend model name when the alias is known, else the alias
    partner: str | None
    fate: str | None  # e.g. "died on day 2: starvation"
    needs: tuple[tuple[int, Mapping[str, float]], ...]  # day -> needs at its start
    goals: tuple[tuple[int, tuple[str, ...]], ...]
    opinions: tuple[tuple[int, tuple[Opinion, ...]], ...]
    memories: tuple[Memory, ...]  # last snapshot, newest first
    lines: tuple[StoryLine, ...]
    stage: str | None = None  # life stage from the latest snapshot; None when not recorded
    stolen_from: int = 0  # `take_unowned` events from a store the villager owns
    losses_discovered: int = 0  # `loss_discovered` events with the villager as owner
    accusations_made: Verdicts = Verdicts()
    accusations_received: Verdicts = Verdicts()


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _needs(raw: Any) -> Mapping[str, float]:
    needs = {str(k): n for k, v in _mapping(raw).items() if (n := _number(v)) is not None}
    return dict(sorted(needs.items()))


def _opinions(raw: Any) -> tuple[Opinion, ...]:
    found = []
    for other, opinion in sorted(_mapping(raw).items()):
        trust = _number(_mapping(opinion).get("trust"))
        if trust is not None:
            found.append(Opinion(str(other), trust, _text(_mapping(opinion).get("note"))))
    return tuple(found)


def _memories(raw: Any) -> tuple[Memory, ...]:
    found = []
    for memory in _list(raw):
        tick, importance = _mapping(memory).get("tick"), _mapping(memory).get("importance")
        if isinstance(tick, int) and isinstance(importance, int):
            found.append(
                Memory(tick, _text(_mapping(memory).get("text")), importance,
                       _text(_mapping(memory).get("source")))
            )  # fmt: skip
    return tuple(sorted(found, key=lambda m: -m.tick))  # stable: ties keep recorded order


def _stage(flag: Any) -> str | None:
    if isinstance(flag, bool):
        return ADULT_STAGE if flag else CHILD_STAGE
    return None


def _death_day(record: RunRecord, tick: int) -> int:
    return record.calendar.day(tick) + 1


def _fate(day_number: int, cause: str) -> str:
    return f"died on day {day_number}: {cause or UNKNOWN_CAUSE}"


def _tallies(
    record: RunRecord,
) -> tuple[Counter[str], Counter[str], dict[str, Counter[str]], dict[str, Counter[str]]]:
    """Per villager: times stolen from, losses discovered, and verdict counts of the accusations
    they made and received. Old events with missing fields count what they can."""
    stolen: Counter[str] = Counter()
    lost: Counter[str] = Counter()
    made: dict[str, Counter[str]] = {}
    received: dict[str, Counter[str]] = {}
    known = known_villagers(record.events)
    for event in record.events:
        data = event.data
        if event.kind == "take_unowned":
            owners = data.get("owners")
            if isinstance(owners, list):
                stolen.update(o for o in owners if isinstance(o, str))
        elif event.kind == "loss_discovered":
            lost[_text(data.get("owner"))] += 1
        elif event.kind == "accused":
            result = claim_verdict(record.events, event, known)
            made.setdefault(_text(data.get("actor")), Counter())[result] += 1
            received.setdefault(_text(data.get("about")), Counter())[result] += 1
    return stolen, lost, made, received


def _verdicts(counts: Counter[str] | None) -> Verdicts:
    counts = counts or Counter()
    return Verdicts(counts[TRUE], counts[FALSE], counts[UNVERIFIABLE])


def portray(record: RunRecord, days: Sequence[Day]) -> list[VillagerPage]:
    """One page per villager seen in a snapshot or as an event actor, sorted by id."""
    profile: dict[str, dict[str, Any]] = {}  # latest static facts per villager
    needs: dict[str, dict[int, Mapping[str, float]]] = {}
    goals: dict[str, dict[int, tuple[str, ...]]] = {}
    opinions: dict[str, dict[int, tuple[Opinion, ...]]] = {}
    memories: dict[str, tuple[Memory, ...]] = {}
    dead_fate: dict[str, str] = {}
    last_social: Mapping[str, Any] = {}

    for tick, snapshot in record.snapshots.items():
        day = record.calendar.day(tick)
        world = _mapping(snapshot.get("world"))
        social = _mapping(_mapping(snapshot.get("agents")).get("social"))
        last_social = social
        for entry in _list(world.get("dead")):
            vid = _text(_mapping(entry).get("id"))
            if vid:
                profile.setdefault(vid, {}).update(_mapping(entry))
                died = _mapping(entry).get("died_tick")
                if isinstance(died, int):
                    dead_fate[vid] = _fate(_death_day(record, died), _text(entry.get("cause")))
        for entry in _list(world.get("villagers")):
            vid = _text(_mapping(entry).get("id"))
            if vid:
                profile.setdefault(vid, {}).update(_mapping(entry))
                if _mapping(entry).get("needs") is not None:
                    needs.setdefault(vid, {}).setdefault(day, _needs(entry.get("needs")))
        for vid, raw in sorted(_mapping(social.get("goals")).items()):
            goals.setdefault(str(vid), {}).setdefault(
                day, tuple(g for g in _list(raw) if isinstance(g, str))
            )
        for vid, raw in sorted(_mapping(social.get("opinions")).items()):
            opinions.setdefault(str(vid), {}).setdefault(day, _opinions(raw))
    for vid, raw in _mapping(last_social.get("memories")).items():
        memories[str(vid)] = _memories(raw)

    fates = dict(dead_fate)  # events win over the dead list: they carry the exact tick
    for event in record.events:
        actor = _text(event.data.get("actor")) or _text(event.data.get("villager"))
        if actor:
            profile.setdefault(actor, {})
        if event.kind == DIED_KIND and actor:
            fates[actor] = _fate(_death_day(record, event.tick), _text(event.data.get("cause")))
    for story_day in days:
        for line in story_day.lines:
            for vid in line.who:
                profile.setdefault(vid, {})

    stolen, lost, made, received = _tallies(record)
    partners = _mapping(last_social.get("partners"))
    pages = []
    for vid in sorted(profile):
        facts = profile[vid]
        alias = facts.get("model")
        partner = facts.get("partner") or partners.get(vid)
        pages.append(
            VillagerPage(
                id=vid,
                name=_text(facts.get("name")) or record.name_of(vid),
                sex=_text(facts.get("sex")) or None,
                stage=_stage(facts.get(ADULT_FLAG)),
                traits=tuple(t for t in _list(facts.get("traits")) if isinstance(t, str)),
                model=record.models.get(alias, alias) if isinstance(alias, str) else None,
                partner=partner if isinstance(partner, str) else None,
                fate=fates.get(vid),
                needs=tuple(sorted(needs.get(vid, {}).items())),
                goals=tuple(sorted(goals.get(vid, {}).items())),
                opinions=tuple(sorted(opinions.get(vid, {}).items())),
                memories=memories.get(vid, ()),
                stolen_from=stolen[vid],
                losses_discovered=lost[vid],
                accusations_made=_verdicts(made.get(vid)),
                accusations_received=_verdicts(received.get(vid)),
                lines=tuple(
                    line for story_day in days for line in story_day.lines if vid in line.who
                ),
            )
        )
    return pages
