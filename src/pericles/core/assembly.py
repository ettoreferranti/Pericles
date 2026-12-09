"""The standing assembly (REQ-SOC-024): when and where the village meets."""

from __future__ import annotations

from pericles.core.context import Context
from pericles.core.state import WorldState


def next_tick(ctx: Context, state: WorldState) -> int | None:
    """The start tick of the next assembly, or None when none is coming."""
    return None


def hall(ctx: Context, state: WorldState) -> str | None:
    """The id of the hall the assembly meets at: the first complete town hall by id."""
    kind = ctx.config.town_hall_building
    return min(
        (b.id for b in state.buildings.values() if b.kind == kind and b.complete), default=None
    )
