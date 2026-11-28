"""Memories villagers form of notable events (ADR-0019 §1)."""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pericles.agents.config import MAX_IMPORTANCE, AgentConfig
from pericles.core.events import Event
from pericles.llm.types import EmbedRequest, Vector

if TYPE_CHECKING:
    from pericles.agents.social import Social

Embed = Callable[[Sequence[EmbedRequest]], list[Vector]]

SOURCES = ("witnessed", "reflection", "hearsay")


@dataclass(frozen=True)
class MemoryItem:
    tick: int
    text: str
    importance: int
    about: tuple[str, ...]  # sorted villager ids
    source: str

    def sort_key(self) -> tuple[int, str, str, int, tuple[str, ...]]:
        """Chronological, ties by text, then the rest, so a list's order is fully determined."""
        return (self.tick, self.text, self.source, self.importance, self.about)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tick": self.tick,
            "text": self.text,
            "importance": self.importance,
            "about": list(self.about),
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> MemoryItem:
        return cls(
            tick=int(data["tick"]),
            text=str(data["text"]),
            importance=int(data["importance"]),
            about=tuple(str(a) for a in data["about"]),
            source=str(data["source"]),
        )


def _pair(data: Mapping[str, Any]) -> list[str]:
    return [str(v) for v in data["villagers"]]


def _text(event: Event, n: Mapping[str, str]) -> tuple[str, tuple[str, ...]] | None:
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
    return None


def notable(event: Event, names: Mapping[str, str]) -> tuple[str, tuple[str, ...]] | None:
    """`(text, about)` if `event` is worth remembering, else None. `about` is sorted ids."""
    found = _text(event, names)
    if found is None:
        return None
    text, about = found
    return text, tuple(sorted(set(about)))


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
