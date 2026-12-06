"""What each villager thinks of the others: a trust score and a short note (ADR-0019)."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from pericles.agents.config import AgentConfig

MAX_TRUST = 1.0


@dataclass(frozen=True)
class Opinion:
    trust: float
    note: str


class Opinions:
    def __init__(self) -> None:
        self.held: dict[str, dict[str, Opinion]] = {}

    def of(self, holder: str) -> dict[str, Opinion]:
        return dict(self.held.get(holder, {}))

    def get(self, holder: str, other: str) -> Opinion | None:
        return self.held.get(holder, {}).get(other)

    def adjust(
        self, holder: str, other: str, delta: float, note: str | None, config: AgentConfig
    ) -> float:
        """Move trust by `delta` (capped per update, kept in [-1, 1]); None keeps the old note.
        Returns how far trust really moved."""
        cap = config.opinion_max_delta
        step = max(-cap, min(cap, delta))
        old = self.get(holder, other) or Opinion(0.0, "")
        trust = max(-MAX_TRUST, min(MAX_TRUST, old.trust + step))
        kept = old.note if note is None else note[: config.opinion_note_chars]
        self.held.setdefault(holder, {})[other] = Opinion(trust, kept)
        return trust - old.trust

    def prune(self, alive: Collection[str]) -> None:
        """The dead hold no opinions; the living keep what they think of them."""
        self.held = {holder: ops for holder, ops in self.held.items() if holder in alive}

    def to_dict(self) -> dict[str, Any]:
        return {
            holder: {
                other: {"trust": op.trust, "note": op.note} for other, op in sorted(ops.items())
            }
            for holder, ops in sorted(self.held.items())
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Opinions:
        opinions = cls()
        for holder, ops in data.items():
            opinions.held[str(holder)] = {
                str(other): Opinion(float(op["trust"]), str(op["note"]))
                for other, op in ops.items()
            }
        return opinions
