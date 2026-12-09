"""A world whose plan.v6 prompt is pinned in `plan_v6_prompt.txt` (M3d Task 8).

The builder uses only APIs that exist on `main` before M3d (commit 37557a7), so the pinned prompt
can be regenerated there: `uv run python tests/pericles/fixtures/plan_v6_world.py <out>` from a
checkout of that commit. `test_v6_prompt_unchanged` renders it on the branch and compares bytes.
"""

from __future__ import annotations

import sys
from pathlib import Path

from pericles.agents.config import AgentConfig
from pericles.agents.plan import catalog_for
from pericles.agents.prompt import Situation, load_template, plan_messages
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry, base_pack_path, load_registry
from pericles.core.context import Context
from pericles.core.events import EventSink
from pericles.core.geometry import Coord
from pericles.core.laws import Law, Penalty, enact, learn
from pericles.core.mapgen import TileMap
from pericles.core.meetings import Meeting
from pericles.core.promises import make
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config

ROWS = ("............",) * 6
CFG = {"board_building": "board", "town_hall_building": "town_hall", "debug_invariants": True}
SITUATION = Situation(("idle",), None, 0, None)


def ctx_of(registry: Registry) -> Context:
    return Context.build(registry, default_config(**CFG))


def build(registry: Registry) -> WorldState:
    """Ana (model) on the square knows a law, is invited to a meeting, owns a house with stores,
    has a partner Bo and owes Bo a promise; Sol (scripted) stands nearby."""
    people = [
        Villager(
            "a", "Ana", Coord(2, 0), model="m", partner="b", home="h1", needs={"hunger": 40.0}
        ),
        Villager("b", "Bo", Coord(4, 2), model="m", partner="a", home="h1"),
        Villager("s", "Sol", Coord(1, 1)),
    ]
    terrain = ["grass" for row in ROWS for _ in row]
    tilemap = TileMap(len(ROWS[0]), len(ROWS), terrain, [0.0] * len(terrain))
    state = WorldState.new(1, tilemap, people)
    state.tick = 30
    state.buildings["b0"] = Building(
        "b0", "board", Coord(0, 0), Ownership("communal"), complete=True
    )
    state.buildings["h1"] = Building(
        "h1", "house", Coord(6, 3), Ownership("shared", ("a", "b")), complete=True
    )
    state.buildings["t1"] = Building(
        "t1", "town_hall", Coord(8, 0), Ownership("communal"), complete=True
    )
    ctx = ctx_of(registry)
    sink = EventSink(state.tick)
    law = Law("", 1, "Leave other people's stores alone.", "villagers", 0, "by_villagers",
              Penalty("fine", (("wood", 3),), "victim"), None)  # fmt: skip
    assert enact(ctx, state, law, "villagers", None, sink) is None
    learn(state, "a", f"law-{state.next_law}", 1, "board", sink)
    state.meetings.pending["meeting-1"] = Meeting.from_dict(
        {
            "id": "meeting-1",
            "caller": "b",
            "topic": "law",
            "text": "Shall we keep the stores closed?",
            "payload": {"op": "repeal", "law_id": f"law-{state.next_law}"},
            "at_tick": 60,
            "hall": "t1",
            "invited": ["a", "b"],
        }
    )
    make(ctx, state, "a", "b", (("berries", 2),), 90, "dialogue-1", sink)
    return state


def render(registry: Registry, state: WorldState, version: str = "plan.v6") -> str:
    config = AgentConfig()
    view = View(
        ctx_of(registry), state, config, NodeIndex(state.nodes.values(), config.index_cell), {}
    )
    villager = state.villagers["a"]
    template = load_template(version)
    system, user = plan_messages(view, villager, SITUATION, catalog_for(view, villager), template)
    return f"{system.content}\n----\n{user.content}"


if __name__ == "__main__":
    registry = load_registry([base_pack_path()])
    Path(sys.argv[1]).write_text(render(registry, build(registry)), encoding="utf-8")
