"""What villagers remember and think of each other (ADR-0019)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pericles.agents.config import AgentConfig
from pericles.agents.memories import MemoryItem, MemoryStore, notable
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.state import WorldState

WITNESSED = "witnessed"
BUILDING_COMPLETED = "building_completed"


class Social:
    def __init__(self) -> None:
        self.memories = MemoryStore()
        self.goals: dict[str, tuple[str, ...]] = {}
        self.positions: dict[str, Coord] = {}
        self.partners: dict[str, str] = {}  # last-known links, which death clears in the world

    def see(self, state: WorldState) -> None:
        """Record where every living villager is and who their partner is."""
        self.positions = {vid: v.pos for vid, v in state.villagers.items()}
        self.partners = {vid: v.partner for vid, v in state.villagers.items() if v.partner}

    def observe(
        self, state: WorldState, events: Sequence[Event], config: AgentConfig
    ) -> list[tuple[str, MemoryItem]]:
        """Form this tick's memories; returns what was added, in order."""
        names = {vid: d.name for vid, d in state.dead.items()}
        names.update((vid, v.name) for vid, v in state.villagers.items())
        added: list[tuple[str, MemoryItem]] = []
        for event in events:
            found = notable(event, names)
            importance = config.memory_importance.get(event.kind)
            if found is None or importance is None:
                continue
            text, about = found
            item = MemoryItem(event.tick, text, importance, about, WITNESSED)
            for vid in self._witnesses(state, event, about, config.perception_radius):
                self.memories.add(vid, item, config.memory_max)
                added.append((vid, item))
        self.memories.prune(state.villagers)
        return added

    def _witnesses(
        self, state: WorldState, event: Event, about: tuple[str, ...], radius: int
    ) -> list[str]:
        if event.kind in ("need_critical", "tool_broken"):
            return [vid for vid in about if vid in state.villagers]
        centres = [self._where(state, vid) for vid in about]
        if event.kind == BUILDING_COMPLETED:
            building = state.buildings.get(str(event.data["building"]))
            centres = [building.origin] if building is not None else []
        points = [c for c in centres if c is not None]
        return [
            vid
            for vid in sorted(state.villagers)
            if vid in about
            or any(self._kin(state, vid, other) for other in about)
            or any(state.villagers[vid].pos.manhattan(p) <= radius for p in points)
        ]

    def _where(self, state: WorldState, vid: str) -> Coord | None:
        villager = state.villagers.get(vid)
        return villager.pos if villager is not None else self.positions.get(vid)

    def _kin(self, state: WorldState, vid: str, other: str) -> bool:
        """True if `vid` is `other`'s partner, parent or child (the dead are looked up too)."""
        if self.partners.get(vid) == other or self.partners.get(other) == vid:
            return True
        return vid in self._parents(state, other) or other in self._parents(state, vid)

    @staticmethod
    def _parents(state: WorldState, vid: str) -> tuple[str, ...]:
        if vid in state.villagers:
            return state.villagers[vid].parents
        dead = state.dead.get(vid)
        return dead.parents if dead is not None else ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "memories": self.memories.to_dict(),
            "goals": {vid: list(g) for vid, g in sorted(self.goals.items())},
            "positions": {vid: list(p) for vid, p in sorted(self.positions.items())},
            "partners": dict(sorted(self.partners.items())),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Social:
        social = cls()
        social.memories = MemoryStore.from_dict(data.get("memories", {}))
        social.goals = {str(v): tuple(str(x) for x in g) for v, g in data.get("goals", {}).items()}
        social.positions = {
            str(v): Coord(int(p[0]), int(p[1])) for v, p in data.get("positions", {}).items()
        }
        social.partners = {str(v): str(p) for v, p in data.get("partners", {}).items()}
        return social
