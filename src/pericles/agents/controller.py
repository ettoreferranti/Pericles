"""Turns world state into intents for due villagers (ADR-0016 §1-§2)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from pericles.agents.config import AgentConfig, ticks_for_hours
from pericles.agents.executor import busy_ticks
from pericles.agents.memories import Embed
from pericles.agents.plan import talkable
from pericles.agents.social import Social
from pericles.agents.view import Decision, Memory, NodeIndex, OriginCache, View
from pericles.core.context import Context
from pericles.core.events import Event
from pericles.core.intents import (
    Construct,
    HoldMeeting,
    Intent,
    MoveTo,
    Sleep,
    StartAction,
    Take,
    Wait,
)
from pericles.core.life import SLEEP
from pericles.core.meetings import present_at
from pericles.core.nodes import Node
from pericles.core.state import Villager, WorldState
from pericles.core.watch import FOLLOW

if TYPE_CHECKING:
    from pericles.agents.dialogue import Dialogues
    from pericles.agents.meetings import Meetings

FAILURES = ("intent_rejected", "move_failed")
INTERRUPTED, ENGINE_CAUSE = "work_interrupted", "engine"
WATCHED = frozenset((*FAILURES, INTERRUPTED))  # the only kinds `failed_event` can accept
ACTION, CONSTRUCTION, TAKE = "action", "construction", "take"
HEARD = (
    "help_refused",
    "dialogue_declined",
    "trade_refused",
    "reported",
)  # dialogue notes the parties remember


class MindFailure(Exception):
    """A mind could not decide; the scripted mind takes over (REQ-AGT-008 AC2)."""


class Mind(Protocol):
    def decide(self, view: View, villager: Villager) -> Decision | None: ...


@runtime_checkable
class Planner(Protocol):
    """A mind that prepares decisions for many villagers at once (ADR-0018 §1)."""

    def prepare(self, view: View, villagers: Sequence[Villager]) -> None: ...

    def decide(self, view: View, villager: Villager) -> Decision | None: ...

    def observe(self, state: WorldState, events: Sequence[Event]) -> None: ...

    def take_events(self) -> list[tuple[str, dict[str, Any]]]: ...

    def to_dict(self) -> dict[str, Any]: ...

    def parse(self, data: Mapping[str, Any]) -> object: ...

    def restore(self, parsed: object) -> None: ...


@runtime_checkable
class Reflector(Protocol):
    """A planner whose adults reflect once a day (REQ-AGT-007)."""

    def reflect(self, view: View, villagers: Sequence[Villager]) -> None: ...


@runtime_checkable
class Invitee(Protocol):
    """A planner whose villagers replan shortly before a meeting they are invited to (R23a)."""

    def meeting_soon_due(self, view: View, villager: Villager) -> bool: ...


@runtime_checkable
class Timed(Protocol):
    """A planner whose villagers move on when the hours of the work they are at are up."""

    def step_due(self, view: View, villager: Villager) -> bool: ...


@runtime_checkable
class Talker(Protocol):
    """A planner whose villagers can ask to talk (REQ-SOC-001)."""

    def take_talks(self) -> list[tuple[str, str, str]]: ...

    def talk_failed(self, view: View, vid: str, reason: str) -> None: ...

    def talked(self, view: View, vid: str, turns: int) -> None: ...

    def fire_dialogue(self, vid: str, at: int) -> None: ...


def failed_event(event: Event) -> bool:
    """True if `event` says the villager's current plan did not work out.

    Work the engine itself stops (depleted node, full carry, known technology) is a failure;
    work the villager or an intervention stops is not.
    """
    if event.kind == INTERRUPTED:
        return event.data.get("cause") == ENGINE_CAUSE
    return event.kind in FAILURES


def _redundant(villager: Villager, intent: Intent) -> bool:
    """True if the villager is already doing what `intent` asks; sending it would restart it."""
    activity = villager.activity
    if isinstance(intent, MoveTo):
        return bool(villager.path) and villager.path[-1] == intent.target
    if activity is None:
        return False
    if isinstance(intent, StartAction):
        return activity.kind == ACTION and (activity.ident, activity.target) == (
            intent.action,
            intent.target,
        )
    if isinstance(intent, Sleep):
        return activity.kind == SLEEP
    if isinstance(intent, Construct):
        return activity.kind == CONSTRUCTION and activity.target == intent.building
    if isinstance(intent, Take):
        return (activity.kind, activity.ident, activity.target) == (
            TAKE,
            intent.item,
            intent.building,
        )
    return False


class Controller:
    def __init__(
        self,
        ctx: Context,
        config: AgentConfig,
        adult: Mind,
        child: Mind,
        minds: Mapping[str, Mind] | None = None,
        embed: Embed | None = None,
        social: Social | None = None,
        dialogues: Dialogues | None = None,
        meetings: Meetings | None = None,
    ) -> None:
        self.ctx = ctx
        self.embed = embed
        self.config = config
        self.adult = adult
        self.child = child
        self.minds = dict(minds or {})
        self.memory: dict[str, Memory] = {}
        self.social = Social() if social is None else social  # shared with the plan minds
        self.dialogues = dialogues
        self.meetings = meetings
        self.fallbacks = 0
        self._heard: list[Event] = []  # dialogue notes for the end-of-tick `observe`
        self._notes: list[tuple[str, dict[str, Any]]] = []  # events of rule-made plans
        self._index: tuple[dict[str, Node], NodeIndex] | None = None
        self._origins = OriginCache()
        self._decider: Mind = adult  # the mind of the last `_decide`

    def view(self, state: WorldState) -> View:
        if self._index is None or self._index[0] is not state.nodes:
            self._index = (state.nodes, NodeIndex(state.nodes.values(), self.config.index_cell))
        return View(
            self.ctx, state, self.config, self._index[1], self.memory, self._origins, self.social
        )

    def intents(self, state: WorldState) -> list[Intent]:
        self.memory = {vid: m for vid, m in self.memory.items() if vid in state.villagers}
        self.social.see(state)
        self.social.visit_square(
            state, self.ctx, self.config, self.embed, calendar=self.ctx.config.calendar
        )
        view = self.view(state)
        due: list[Villager] = []
        for vid in sorted(state.villagers):
            villager = state.villagers[vid]
            memory = self.memory.get(vid)
            if memory is None:
                memory = self.memory[vid] = Memory()
            # Due: idle time over, and either free (no path, no activity), urgent, or with a
            # meeting soon that has not yet made them replan (ADR-0025 decision 13).
            if state.tick < memory.idle_until:
                continue
            busy = villager.path or villager.activity is not None
            if (
                busy
                and not view.urgent(villager)
                and not self._meeting_soon(view, villager)
                and not self._step_due(view, villager)
            ):
                continue
            due.append(villager)
        if self._reflecting(state.tick):
            self._reflect(view, state)
        for key, planner in self._planners():
            group = [v for v in due if v.adult and v.model == key]
            if group:
                planner.prepare(view, group)
        talks = {
            vid: (planner, partner, goal)
            for _, planner in self._talkers()
            for vid, partner, goal in planner.take_talks()
        }
        intents: list[Intent] = []
        for villager in due:
            if villager.id in talks:
                continue  # the dialogue below is this villager's intent this tick
            memory = self.memory[villager.id]
            decision = self._decide(view, villager)
            # A watch belongs to its plan step: when the mind's step is not a watch step, an
            # intent that ends the watch goes out, whatever else is decided (REQ-SOC-021).
            ending = villager.watch is not None and not self._on_watch_step(villager)
            if decision is None:
                memory.idle_until = self._idle_until(state.tick, villager)
                if ending:
                    intents.append(Wait(villager.id))
                continue
            if _redundant(villager, decision.intent):
                if ending:
                    intents.append(decision.intent)  # a Wait would stop the walk it is on
                continue
            if decision.template is not None and memory.job != decision.job:
                self._note_plan(villager, decision)
            view.remember(villager.id, memory, decision.target, decision.job)
            if isinstance(decision.intent, Wait):
                memory.idle_until = self._idle_until(state.tick, villager)
                if ending:
                    intents.append(decision.intent)
                continue
            intents.append(decision.intent)
        intents.extend(self._converse(view, talks))
        intents.extend(self._hold_meetings(view))
        return intents

    def _hold_meetings(self, view: View) -> list[Intent]:
        """A `HoldMeeting` for each meeting that starts this tick, with the speeches and votes
        of the attendees present at the start of it (REQ-SOC-005, REQ-SOC-024). An ad-hoc
        meeting's is sent by its caller even when too few are present, so the engine closes the
        meeting for want of a quorum; an assembly's comes from its first attendee by id, and
        none is sent when nobody came (the engine closes it at the end of the tick). Nothing is
        asked of the LLM below the quorum, or when the meeting cannot be held at all (its hall
        is gone, its caller is dead: the engine closes it itself)."""
        state, runner = view.state, self.meetings
        if runner is None:
            return []
        out: list[Intent] = []
        for meeting in sorted(state.meetings.pending.values(), key=lambda m: m.id):
            if meeting.at_tick != state.tick or meeting.town_hall not in state.buildings:
                continue
            if not meeting.assembly and meeting.caller not in state.villagers:
                continue
            present = sorted(present_at(self.ctx, state, meeting))
            if meeting.assembly and not present:
                continue
            sender = present[0] if meeting.assembly else meeting.caller
            if len(present) < self.ctx.config.meeting_quorum:
                out.append(HoldMeeting(sender, meeting.id))
            else:
                out.append(runner.run(view, meeting, present))
        return out

    def _note_plan(self, villager: Villager, decision: Decision) -> None:
        """`plan_made` for a plan a scripted rule made (REQ-AGT-008 AC3): no model, no ask."""
        step = {"action": "take", "target": decision.target}
        self._notes.append(
            (
                "plan_made",
                {
                    "actor": villager.id,
                    "triggers": [],
                    "goal": f"take food from {decision.target}",
                    "steps": [step],
                    "reason": "hungry, no food at hand, and no one in sight",
                    "retries": 0,
                    "template": decision.template,
                    "model": None,
                },
            )
        )

    def _on_watch_step(self, villager: Villager) -> bool:
        """Whether the mind that just decided for `villager` is on a watch step. Minds that
        cannot say (the scripted ones) never are."""
        report = getattr(self._decider, "on_watch_step", None)
        return bool(report(villager.id)) if report is not None else False

    def _meeting_soon(self, view: View, villager: Villager) -> bool:
        """Whether `villager`'s planner would fire `meeting_soon` for them now."""
        planner = self.minds.get(villager.model or "") if villager.adult else None
        return isinstance(planner, Invitee) and planner.meeting_soon_due(view, villager)

    def _step_due(self, view: View, villager: Villager) -> bool:
        """Whether `villager`'s planner says the hours of the work they are at are up."""
        planner = self.minds.get(villager.model or "") if villager.adult else None
        return isinstance(planner, Timed) and planner.step_due(view, villager)

    def _idle_until(self, tick: int, villager: Villager) -> int:
        """When a villager with nothing to do is asked again: after `idle_ticks`, but next tick
        for a follower, who must keep up with a walker (REQ-SOC-021)."""
        following = villager.watch is not None and villager.watch.mode == FOLLOW
        return tick + (1 if following else self.config.idle_ticks)

    def _converse(self, view: View, talks: Mapping[str, tuple[Talker, str, str]]) -> list[Intent]:
        """Pair the talk requests in initiator order, run the dialogues, and hand back the
        agreements (ADR-0020 §5); the initiator's `Converse` also carries what either party said
        (claims, laws told), each outcome naming its speaker."""
        villagers = view.state.villagers
        paired: dict[str, str] = {}  # each villager in a dialogue -> the other party
        pairs: list[tuple[str, str, str]] = []
        for vid in sorted(talks):
            planner, partner, goal = talks[vid]
            other = villagers.get(partner)
            if vid in paired:
                with_whom = villagers[paired[vid]].name
                planner.talk_failed(view, vid, f"you are already talking with {with_whom}")
            elif partner in paired:
                planner.talk_failed(view, vid, f"{villagers[partner].name} is busy")
            elif self.dialogues is None or other is None or not talkable(other):
                name = other.name if other is not None else partner
                planner.talk_failed(view, vid, f"{name} cannot talk now")
            else:
                pairs.append((vid, partner, goal))
                paired.update({vid: partner, partner: vid})
        if not pairs or self.dialogues is None:
            return []
        agreed = self.dialogues.run(view, pairs)
        for talk in self.dialogues.finished:
            talks[talk.initiator][0].talked(view, talk.initiator, len(talk.turns))
            self._heard.extend(
                Event(view.tick, 0, kind, data) for kind, data in talk.notes if kind in HEARD
            )
            if talk.outcomes or talk.notes:
                at = view.tick + busy_ticks(view, len(talk.turns))  # the talk step's end
                for vid in (talk.initiator, talk.partner):
                    mind = self._talker(villagers[vid])
                    if mind is not None:
                        mind.fire_dialogue(vid, at)
                        memory = self.memory[vid]  # due then, so the trigger fires
                        memory.idle_until = min(memory.idle_until, at)
        return list(agreed)

    def _talker(self, villager: Villager) -> Talker | None:
        mind = self.minds.get(villager.model) if villager.model is not None else None
        return mind if isinstance(mind, Talker) else None

    def _talkers(self) -> list[tuple[str, Talker]]:
        return [(k, m) for k, m in self._planners() if isinstance(m, Talker)]

    def _reflecting(self, tick: int) -> bool:
        calendar = self.ctx.config.calendar
        per_hour = ticks_for_hours(calendar.tick_minutes, 1.0)
        return tick % calendar.ticks_per_day == self.config.reflection_hour * per_hour

    def _reflect(self, view: View, state: WorldState) -> None:
        """Every living adult on a reflecting planner, due or not, in id order."""
        adults = [state.villagers[vid] for vid in sorted(state.villagers)]
        for key, planner in self._planners():
            group = [v for v in adults if v.adult and v.model == key]
            if group and isinstance(planner, Reflector):
                planner.reflect(view, group)

    def _planners(self) -> list[tuple[str, Planner]]:
        return [(k, m) for k, m in sorted(self.minds.items()) if isinstance(m, Planner)]

    def events(self) -> list[tuple[str, dict[str, Any]]]:
        """Agent events since the last call, planner by planner in model-key order."""
        out, self._notes = self._notes, []
        for _, planner in self._planners():
            out.extend(planner.take_events())
        if self.dialogues is not None:
            out.extend(self.dialogues.take_events())
        if self.meetings is not None:
            out.extend(self.meetings.take_events())
        out.extend(self.social.take_events())
        return out

    def _decide(self, view: View, villager: Villager) -> Decision | None:
        self._decider = self.child
        if not villager.adult:
            return self.child.decide(view, villager)
        mind = self.minds.get(villager.model) if villager.model is not None else None
        self._decider = self.adult if mind is None else mind
        if mind is None:
            return self.adult.decide(view, villager)
        try:
            return mind.decide(view, villager)
        except MindFailure:
            self.fallbacks += 1
            self._decider = self.adult
            return self.adult.decide(view, villager)

    def observe(self, state: WorldState, events: Sequence[Event]) -> None:
        """Form memories (the parties' dialogue notes after the engine's events), then learn
        from failures (avoid the target, or idle)."""
        # Numbered after the engine's events of their tick, so no (tick, seq) is shared.
        last = {e.tick: e.seq for e in events}
        heard = [replace(e, seq=last.get(e.tick, -1) + 1 + i) for i, e in enumerate(self._heard)]
        self._heard = []
        self.social.observe(
            state,
            [*events, *heard],
            self.config,
            self.embed,
            calendar=self.ctx.config.calendar,
        )
        if self.config.scripted.opportunist:
            self._stopped(state, events)
        for event in events:
            if event.kind not in WATCHED or not failed_event(event):
                continue
            memory = self.memory.get(str(event.data.get("actor")))
            if memory is None:
                continue
            if memory.target is not None:
                memory.avoid[memory.target] = state.tick + self.config.avoid_ticks
                memory.target = memory.job = None
            else:
                memory.idle_until = state.tick + self.config.idle_ticks
        for memory in self.memory.values():
            if memory.avoid and min(memory.avoid.values()) <= state.tick:
                memory.avoid = {t: until for t, until in memory.avoid.items() if until > state.tick}
        for _, planner in self._planners():
            planner.observe(state, events)
            woken = getattr(planner, "take_woken", None)
            for vid in woken() if woken is not None else ():
                if vid in self.memory:
                    self.memory[vid].idle_until = min(self.memory[vid].idle_until, state.tick)

    def _stopped(self, state: WorldState, events: Sequence[Event]) -> None:
        """A villager stopped at a store stays off it until the day ends (REQ-AGT-008 AC3)."""
        per_day = self.ctx.config.calendar.ticks_per_day
        for event in events:
            store, memory = event.data.get("store"), self.memory.get(str(event.data.get("target")))
            if event.kind == "intervened" and store is not None and memory is not None:
                memory.avoid[str(store)] = (state.tick // per_day + 1) * per_day

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "fallbacks": self.fallbacks,
            "memory": {vid: self.memory[vid].to_dict() for vid in sorted(self.memory)},
            "social": self.social.to_dict(),
        }
        planners = self._planners()
        if planners:
            out["minds"] = {key: planner.to_dict() for key, planner in planners}
        return out

    def load(self, data: Mapping[str, Any]) -> None:
        """Restore from `to_dict` output. On error the controller is left unchanged.

        The Social is restored in place: the plan minds hold the same object."""
        fallbacks = int(data.get("fallbacks", 0))
        memory = {str(k): Memory.from_dict(v) for k, v in data.get("memory", {}).items()}
        social = Social.from_dict(data.get("social", {}))
        minds = data.get("minds", {})
        parsed = [(p, p.parse(minds[key])) for key, p in self._planners() if key in minds]
        self.fallbacks, self.memory = fallbacks, memory
        self.social.replace_with(social)
        for planner, value in parsed:
            planner.restore(value)
