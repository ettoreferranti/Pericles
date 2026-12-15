"""What every intention module shares: the none sentinel and the shape of a field (REQ-AGT-013)."""

from __future__ import annotations

from dataclasses import dataclass

from pericles.agents.config import AgentConfig

NONE_VALUE = "none"  # what an optional enum field says when it names nothing


@dataclass(frozen=True)
class Field:
    """One field of an intention: `values` is its enum, or None for free text of up to
    `max_chars` characters; `many` makes it a list of `values`."""

    name: str
    values: tuple[str, ...] | None
    max_chars: int | None
    many: bool = False


def enum_field(name: str, values: tuple[str, ...], *, many: bool = False) -> Field:
    return Field(name, values, None, many)


def count_values(top: int) -> tuple[str, ...]:
    """The whole numbers 1 to `top` as enum values."""
    return tuple(str(n) for n in range(1, top + 1))


def hour_values(config: AgentConfig) -> tuple[str, ...]:
    """The whole hours 1 to the longest watch, for every hours field."""
    return count_values(max(1, int(config.intent_watch_max_hours)))
