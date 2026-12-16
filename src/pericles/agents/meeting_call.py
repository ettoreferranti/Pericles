"""Whether the engine would take a villager's call of a meeting now (REQ-AGT-013 AC1).

The judge is core's own check of a call (`meetings._call_problem`), so the menu and the step
planner refuse exactly what the engine would: a meeting pending at the hall, the hall taken by
the assembly, the caller's cooldown, the village's meetings for the day. It is asked as if the
villager stood at the hall, with a resolution as the topic (a topic every hall takes; the
payload and text of the real proposal are judged by the planner), because the villager walks
there first. Core is frozen this milestone, so the check is imported by its private name; a
public alias belongs in core.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from pericles.agents.expand_job import Unexpandable
from pericles.agents.view import View
from pericles.core.intents import CallMeeting
from pericles.core.meetings import _call_problem
from pericles.core.state import Villager

PROBE_TOPIC = "proposal"  # takes no payload, so only the call itself is judged
PROBE_TEXT = "?"
# core's refusal codes in plain words; any other refusal is named by its code
REFUSALS = {
    "meeting_pending": "a meeting is already called at {hall}",
    "hall_busy": "the village assembly meets at {hall} then",
    "cooldown": "you called a meeting not long ago",
    "daily_limit": "the village has called as many meetings as it may today",
}
REFUSED = "a meeting cannot be called at {hall} now ({code})"


def call_refusal(view: View, villager: Villager, hall: str) -> str | None:
    """Why the engine would refuse `villager` calling a meeting at the town hall `hall` now,
    in plain words, or None if it would take the call."""
    building = view.state.buildings[hall]
    there = replace(villager, pos=view.tiles(building)[0])
    state = replace(view.state, villagers={**view.state.villagers, villager.id: there})
    code = _call_problem(view.ctx, state, CallMeeting(villager.id, PROBE_TOPIC, PROBE_TEXT, {}))
    if code is None:
        return None
    return REFUSALS.get(code, REFUSED).format(hall=hall, code=code)


def hall_to_call(view: View, villager: Villager, halls: Sequence[str]) -> str | Unexpandable:
    """The nearest of `halls` (then the lowest id) where the engine would take the call now;
    else the nearest one's refusal. `halls` must not be empty."""
    buildings = view.state.buildings
    ordered = sorted(halls, key=lambda h: (villager.pos.manhattan(buildings[h].origin), h))
    first: str | None = None
    for hall in ordered:
        refusal = call_refusal(view, villager, hall)
        if refusal is None:
            return hall
        first = first or refusal
    assert first is not None, "no hall to call a meeting at"
    return Unexpandable(first)
