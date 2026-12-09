"""The deterministic tick loop (REQ-SIM-002, ADR-0001, ADR-0013, ADR-0014)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import partial

from pericles.core import (
    assembly,
    board,
    construction,
    contracts,
    exchange,
    laws,
    lessons,
    life,
    lifecycle,
    meetings,
    offices,
    penalties,
    permissions,
    promises,
    violations,
    watch,
    work,
)
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import (
    AcceptCouple,
    CallMeeting,
    Confiscate,
    Construct,
    Converse,
    Craft,
    Deliver,
    Deposit,
    Detain,
    Eat,
    Fine,
    Give,
    HoldMeeting,
    Inspect,
    Intent,
    Intervene,
    MoveTo,
    PlaceBuilding,
    Post,
    ProposeCouple,
    ProposeTopic,
    Release,
    Research,
    Resign,
    SetHome,
    Sleep,
    SpendCommunal,
    StartAction,
    StartWatch,
    Take,
    TerminateContract,
    Wait,
)
from pericles.core.invariants import InvariantError, check_tick, item_totals
from pericles.core.mapgen import TileMap
from pericles.core.modifiers import expire
from pericles.core.nodes import regrow
from pericles.core.pathfinding import TerrainCostField, find_path
from pericles.core.state import WorldState

Handler = Callable[[WorldState, Intent, EventSink], None]


def _in_order(intents: Sequence[Intent]) -> list[Intent]:
    """`intents` sorted by `Intent.sort_key`. While no two share an actor and a kind, the
    canonical JSON at the end of the key never decides, so it is not built."""
    if len({(i.actor, i.kind) for i in intents}) == len(intents):
        return sorted(intents, key=lambda i: (i.actor, i.kind))
    return sorted(intents, key=lambda i: i.sort_key())


class Engine:
    def __init__(
        self,
        registry: Registry,
        config: EngineConfig | None = None,
        restricted: frozenset[str] = frozenset(),
    ) -> None:
        self.registry = registry
        self.config = config if config is not None else EngineConfig()
        self.context = Context.build(registry, self.config, restricted)
        self._handlers: dict[type[Intent], Handler] = {
            MoveTo: self._move_to,
            Wait: self._wait,
            StartAction: partial(work.start_action, self.context),
            PlaceBuilding: partial(construction.place_building, self.context),
            Deliver: partial(construction.deliver, self.context),
            Construct: partial(construction.construct, self.context),
            Deposit: partial(construction.deposit, self.context),
            Take: partial(construction.take, self.context),
            Inspect: partial(construction.inspect, self.context),
            Craft: partial(work.start_recipe, self.context),
            Research: partial(work.start_research, self.context),
            Eat: partial(life.eat, self.context),
            Sleep: partial(life.sleep, self.context),
            SetHome: partial(lifecycle.set_home, self.context),
            ProposeCouple: partial(lifecycle.propose_couple, self.context),
            AcceptCouple: partial(lifecycle.accept_couple, self.context),
            Give: partial(exchange.give, self.context),
            Converse: partial(exchange.converse, self.context),
            StartWatch: partial(watch.start, self.context),
            Intervene: partial(work.intervene, self.context),
            Post: partial(board.post, self.context),
            CallMeeting: partial(meetings.call, self.context),
            ProposeTopic: partial(assembly.propose, self.context),
            Resign: partial(offices.resign, self.context),
            Fine: partial(permissions.penalise, self.context),
            Confiscate: partial(permissions.penalise, self.context),
            Detain: partial(permissions.detain, self.context),
            Release: partial(permissions.release, self.context),
            SpendCommunal: partial(permissions.spend, self.context),
            TerminateContract: partial(contracts.terminate, self.context),
        }
        self._cache: tuple[TileMap, tuple[tuple[str, str, Coord], ...], TerrainCostField] | None = (
            None  # pragma: no mutate - cache sentinel; any non-matching value just forces a rebuild
        )
        self._path_scope: tuple[TerrainCostField, int] | None = None
        self._paths: dict[tuple[Coord, Coord], list[Coord] | None] = {}

    def register(self, intent_type: type[Intent], handler: Handler) -> None:
        self._handlers[intent_type] = handler

    def interrupt(
        self, state: WorldState, villager_id: str, sink: EventSink, cause: str = "intervened"
    ) -> None:
        """Interrupt a villager's work on behalf of someone else (REQ-SIM-008 AC3)."""
        work.interrupt(self.context, state, state.villagers[villager_id], sink, cause=cause)

    def kill(self, state: WorldState, villager_id: str, cause: str, sink: EventSink) -> None:
        """Kill a villager (god powers, interventions, tests); the usual death rules apply."""
        lifecycle.die(self.context, state, villager_id, cause, sink)

    def _settle_social(self, state: WorldState, sink: EventSink) -> None:
        """Judge due promises, then finish due lessons (REQ-SOC-002, REQ-SOC-003)."""
        promises.judge(state, sink)
        lessons.finish(self.context, state, sink)

    def step(self, state: WorldState, intents: Sequence[Intent]) -> tuple[WorldState, list[Event]]:
        sink = EventSink(state.tick)
        before = item_totals(state) if self.config.debug_invariants else None
        # Agreements first, in actor order, against the state their dialogue saw; then the
        # rest shuffled (ADR-0020 amendment 2026-11-28).
        ordered = _in_order(intents)
        agreed = [i for i in ordered if isinstance(i, Converse)]
        rest = [i for i in ordered if not isinstance(i, (Converse, HoldMeeting))]
        state.rng.shuffle(rest)
        acted: set[str] = set()
        # Holding a meeting is not its sender's turn (REQ-SOC-005): it runs first, judged on the
        # state at the start of the tick, and neither interrupts the sender nor uses up their
        # intent.
        for holding in (i for i in ordered if isinstance(i, HoldMeeting)):
            meetings.hold(self.context, state, holding, sink)
        for intent in agreed + rest:
            reason = None
            block = None
            if intent.actor not in state.villagers:
                reason = "unknown_actor"
            elif intent.actor in acted:
                reason = "duplicate_intent"
            elif type(intent) not in self._handlers:
                reason = "unknown_intent"
            elif (
                not state.villagers[intent.actor].adult
                and intent.kind not in self.config.child_intents
            ):
                reason = "too_young"
            elif (block := violations.blocked(self.context, state, intent)) is not None:
                reason = f"{violations.FORBIDDEN}:{block}"
            elif isinstance(intent, MoveTo) and permissions.confines(self.context, state, intent):
                reason = "detained"
            if reason is not None:
                sink.emit("intent_rejected", actor=intent.actor, intent=intent.kind, reason=reason)
                if block is not None:
                    violations.log_blocked(state, intent, block, sink)
                continue
            acted.add(intent.actor)
            actor = state.villagers[intent.actor]
            work.interrupt(self.context, state, actor, sink, cause="actor")
            if not (isinstance(intent, MoveTo) and intent.keep_watch):
                watch.end(actor, sink, watch.SLEEP if isinstance(intent, Sleep) else watch.INTENT)
            self._handlers[type(intent)](state, intent, sink)
        self._advance_work(state, sink)
        self._advance_movement(state, sink)
        for vid, cause in life.update_needs(self.context, state, sink):
            lifecycle.die(self.context, state, vid, cause, sink)
        watch.settle(state, sink)
        lifecycle.births(self.context, state, sink)
        lifecycle.expire_proposals(state, sink)
        if (state.tick + 1) % self.config.calendar.ticks_per_day == 0:
            regrow(state.nodes.values(), self.registry)
            lifecycle.old_age_deaths(self.context, state, sink)
            lifecycle.come_of_age(self.context, state, sink)
            lifecycle.conceive(self.context, state, sink)
        self._settle_social(state, sink)
        lifecycle.witness(self.context, state, sink.events)
        penalties.settle(self.context, state, sink)
        assembly.schedule(self.context, state, sink)
        meetings.settle(self.context, state, sink)
        offices.settle(self.context, state, sink)
        permissions.settle(self.context, state, sink)
        contracts.settle(self.context, state, sink)
        laws.learn_from_board(self.context, state, sink)
        state.modifiers = expire(state.modifiers, state.tick + 1)
        state.tick += 1
        if before is not None:
            problems = check_tick(self.context, before, state, sink.events)
            if problems:
                raise InvariantError(f"tick {state.tick - 1}: " + "; ".join(problems))
        return state, sink.events

    def _advance_work(self, state: WorldState, sink: EventSink) -> None:
        for vid in sorted(state.villagers):
            villager = state.villagers[vid]
            activity = villager.activity
            if activity is None:
                continue
            if activity.kind == life.SLEEP:
                continue
            if activity.kind == "construction":
                construction.progress(self.context, state, villager, sink)
                continue
            activity.done += activity.speed
            if activity.done >= activity.work - work.EPSILON:
                work.complete(self.context, state, villager, sink)

    def _cost_field(self, state: WorldState) -> TerrainCostField:
        """Cached per tilemap object and building layout (ADR-0014 §7).

        Blocked tiles depend only on each building's id, kind and origin, none of which change
        once it is placed, so the layout is the cache key."""
        layout = tuple((b.id, b.kind, b.origin) for b in state.buildings.values())
        cache = self._cache
        if cache is not None and cache[0] is state.tilemap and cache[1] == layout:
            return cache[2]
        blocked = construction.blocked_tiles(self.context, state)
        field = TerrainCostField(state.tilemap, self.registry, blocked.__contains__)
        self._cache = (state.tilemap, layout, field)
        return field

    def _path(self, state: WorldState, start: Coord, goal: Coord) -> list[Coord] | None:
        """`find_path` on the current cost field, remembered for the rest of the day.

        A path depends only on the field, start and goal, so a remembered one is the same
        path; starting afresh each day and with each new field bounds what is kept. Callers
        must not change the returned list."""
        field = self._cost_field(state)
        day = state.tick // self.config.calendar.ticks_per_day
        scope = self._path_scope
        if scope is None or scope[0] is not field or scope[1] != day:
            self._path_scope = (field, day)
            self._paths = {}
        key = (start, goal)
        if key not in self._paths:
            self._paths[key] = find_path(field, start, goal)
        return self._paths[key]

    def _move_to(self, state: WorldState, intent: Intent, sink: EventSink) -> None:
        assert isinstance(intent, MoveTo)
        villager = state.villagers[intent.actor]
        path = self._path(state, villager.pos, intent.target)
        villager.move_progress = 0.0
        if path is None:
            villager.path = []
            sink.emit(
                "move_failed", actor=villager.id, target=list(intent.target), reason="no_path"
            )
        elif len(path) == 1:
            villager.path = []
            sink.emit("arrived", actor=villager.id, at=list(villager.pos))
        else:
            villager.path = path[1:]
            sink.emit(
                "move_started", actor=villager.id, target=list(intent.target), steps=len(path) - 1
            )

    def _wait(self, state: WorldState, intent: Intent, sink: EventSink) -> None:
        villager = state.villagers[intent.actor]
        if villager.path:
            villager.path = []
            villager.move_progress = 0.0
            sink.emit("stopped", actor=villager.id, at=list(villager.pos))

    def _advance_movement(self, state: WorldState, sink: EventSink) -> None:
        field = self._cost_field(state)
        for vid in sorted(state.villagers):
            villager = state.villagers[vid]
            if not villager.path:
                continue
            villager.move_progress += 1.0
            while villager.path:
                cost = field.cost(villager.path[0])
                if cost is None:
                    target = villager.path[-1]
                    villager.path = []
                    villager.move_progress = 0.0
                    sink.emit("move_failed", actor=vid, target=list(target), reason="blocked")
                    break
                if villager.move_progress < cost:
                    break
                villager.move_progress -= cost
                villager.pos = villager.path.pop(0)
                sink.emit("moved", actor=vid, to=list(villager.pos))
                if not villager.path:
                    villager.move_progress = 0.0
                    sink.emit("arrived", actor=vid, at=list(villager.pos))
