"""The town-square board: notices adults pin up (REQ-SOC-004)."""

from __future__ import annotations

from pericles.core.buildings import building_tiles
from pericles.core.context import Context, reject
from pericles.core.events import EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import Intent, Post
from pericles.core.state import WorldState

POSTED = "board_posted"


def square_tiles(ctx: Context, state: WorldState) -> list[Coord]:
    """The tiles of every complete board; the town square lies within `square_radius` of one.
    The board is the building kind named by `board_building` (none, if that is empty)."""
    kind = ctx.config.board_building
    return [
        tile
        for b in state.buildings.values()
        if b.kind == kind and b.complete
        for tile in building_tiles(b, ctx.registry)
    ]


def on_square(ctx: Context, state: WorldState, pos: Coord) -> bool:
    """Whether `pos` is within `square_radius` of a complete board."""
    radius = ctx.config.square_radius
    return any(pos.manhattan(tile) <= radius for tile in square_tiles(ctx, state))


def one_line(text: str, limit: int) -> str:
    """`text` with whitespace collapsed to single spaces, cut to `limit` characters."""
    return " ".join(text.split())[:limit].rstrip()


def post(ctx: Context, state: WorldState, intent: Intent, sink: EventSink) -> None:
    assert isinstance(intent, Post)
    if not on_square(ctx, state, state.villagers[intent.actor].pos):
        return reject(sink, intent, "not_on_square")
    text = one_line(intent.text, ctx.config.board_post_max_chars)
    if not text:
        return reject(sink, intent, "empty_text")
    seq = sum(1 for e in sink.events if e.kind == POSTED)
    sink.emit(
        POSTED,
        actor=intent.actor,
        post_id=f"post-{state.tick}-{seq}",
        text=text,
        accusation=intent.accusation,
        about=intent.about,
        act=intent.act,
        victim=intent.victim,
        law_id=intent.law_id,
    )
