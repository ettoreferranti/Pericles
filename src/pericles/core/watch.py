"""Standing watches: guard, patrol, follow and keep_watch (REQ-SOC-021, ADR-0023 §5).

A watch is a villager field, not an `Activity`, so nothing can intervene against it. Guard and
keep_watch are stationary; patrol and follow move agent-side with `MoveTo(keep_watch=True)`.
"""

from __future__ import annotations

from pericles.core.context import Context, reject
from pericles.core.events import EventSink
from pericles.core.intents import WATCH_MODES, Intent, StartWatch
from pericles.core.state import Villager, Watch, WorldState

GUARD, PATROL, FOLLOW, KEEP_WATCH = WATCH_MODES
AT_BUILDING = (GUARD, PATROL)
STATIONARY = (GUARD, KEEP_WATCH)
DONE, INTENT, SLEEP, TARGET_GONE = "done", "intent", "sleep", "target_gone"


def end(villager: Villager, sink: EventSink, reason: str) -> None:
    """Drop `villager`'s watch, if any, and say why."""
    watch = villager.watch
    if watch is None:
        return
    villager.watch = None
    sink.emit("watch_ended", actor=villager.id, mode=watch.mode, target=watch.target, reason=reason)


def start(ctx: Context, state: WorldState, intent: Intent, sink: EventSink) -> None:
    assert isinstance(intent, StartWatch)
    villager = state.villagers[intent.actor]
    if intent.mode not in WATCH_MODES:
        return reject(sink, intent, "unknown_mode")
    if intent.minutes < 1:
        return reject(sink, intent, "bad_duration")
    if intent.mode in AT_BUILDING:
        if intent.target is None or intent.target not in state.buildings:
            return reject(sink, intent, "unknown_building")
    elif intent.mode == FOLLOW:
        if intent.target is None or intent.target not in state.villagers:
            return reject(sink, intent, "unknown_villager")
        if intent.target == villager.id:
            return reject(sink, intent, "self_target")
    elif intent.target is not None:
        return reject(sink, intent, "no_target_wanted")
    tick_minutes = ctx.config.calendar.tick_minutes
    ticks = -(-intent.minutes // tick_minutes)  # ceiling: at least one tick
    villager.watch = Watch(intent.mode, intent.target, state.tick + ticks)
    if intent.mode in STATIONARY and villager.path:
        villager.path = []
        villager.move_progress = 0.0
        sink.emit("stopped", actor=villager.id, at=list(villager.pos))
    sink.emit("watch_started", actor=villager.id, mode=intent.mode, target=intent.target)


def settle(state: WorldState, sink: EventSink) -> None:
    """End the watches that ran out, or that follow someone no longer in the village."""
    for vid in sorted(state.villagers):
        villager = state.villagers[vid]
        watch = villager.watch
        if watch is None:
            continue
        if watch.mode == FOLLOW and watch.target not in state.villagers:
            end(villager, sink, TARGET_GONE)
        elif state.tick + 1 >= watch.until_tick:
            end(villager, sink, DONE)
