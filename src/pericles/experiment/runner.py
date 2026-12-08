"""Drive engine and agents, persist each tick, snapshot, resume after crashes (REQ-EXP-003)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from pericles.core import laws
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.intents import Intent
from pericles.core.state import WorldState
from pericles.experiment.config import LawChange, LawsSpec
from pericles.experiment.rundir import RunDirectory, RunDirectoryError

IntentSource = Callable[[WorldState], Sequence[Intent]]


class Agents(Protocol):
    def intents(self, state: WorldState) -> Sequence[Intent]: ...

    def observe(self, state: WorldState, events: Sequence[Event]) -> None: ...

    def events(self) -> Sequence[tuple[str, Mapping[str, Any]]]: ...

    def to_dict(self) -> dict[str, Any]: ...


class SourceAgents:
    """A plain intent function (tests, replays) as stateless agents."""

    def __init__(self, source: IntentSource) -> None:
        self.source = source

    def intents(self, state: WorldState) -> Sequence[Intent]:
        return self.source(state)

    def observe(self, state: WorldState, events: Sequence[Event]) -> None:
        return None

    def events(self) -> Sequence[tuple[str, Mapping[str, Any]]]:
        return ()

    def to_dict(self) -> dict[str, Any]:
        return {}


def agent_events(
    tick: int, start: int, notes: Sequence[tuple[str, Mapping[str, Any]]]
) -> list[Event]:
    """Agent notes as events of `tick`, numbered on from the engine's (ADR-0018 §6)."""
    return [Event(tick, start + i, kind, dict(data)) for i, (kind, data) in enumerate(notes)]


class LawChangeError(RuntimeError):
    """A law change the experiment asked for was refused at run time; load-time validation
    should make this impossible."""


class Authority:
    """The experimenter's laws, applied at tick boundaries (REQ-SOC-007 AC3).

    Initial laws are enacted when the run is at tick 0 and each scheduled change when the run
    reaches its tick, in both cases before the controller decides. An amend or repeal the law's
    state no longer allows (the villagers repealed it first) is logged as
    `authority_change_skipped` and the run carries on. A snapshot is taken at the end
    of a tick, so a change due at the snapshot's tick has not been applied yet and fires again on
    resume, while earlier ones are already in the restored state. The last tick's events are
    kept so that a tick which failed half way and is retried in-process is not applied twice."""

    def __init__(self, spec: LawsSpec) -> None:
        self.spec = spec
        self._done: tuple[int, list[Event]] | None = None
        self.ids: dict[str, str] = {}  # ref -> the id the engine gave the law

    def to_dict(self) -> dict[str, Any]:
        return {"ids": dict(self.ids)}

    def load(self, data: Mapping[str, Any]) -> None:
        self.ids = {str(k): str(v) for k, v in data.get("ids", {}).items()}
        self._done = None

    def apply(self, ctx: Context, state: WorldState) -> list[Event]:
        tick = state.tick
        if self._done is not None and self._done[0] == tick:
            return list(self._done[1])  # a retried tick: the state has them, the log may not
        sink = EventSink(tick)
        if tick == 0:
            for initial in self.spec.initial:
                problem = laws.enact(ctx, state, initial.law, "authority", None, sink)
                self._check(problem, "initial law")
                self._remember(initial.ref, sink)
        for change in self.spec.schedule:
            if change.tick != tick:
                continue
            problem = self._change(ctx, state, change, sink)
            if problem is None:
                continue
            if change.op == "enact":
                self._check(problem, f"enact at tick {tick}")
            else:
                # the villagers may have repealed or rewritten the law first (ADR-0024 §2)
                sink.emit(
                    "authority_change_skipped",
                    ref=change.ref,
                    op=change.op,
                    law_id=self.ids[change.ref],
                    reason=problem,
                )
        self._done = (tick, sink.events)
        return sink.events

    def _remember(self, ref: str, sink: EventSink) -> None:
        enacted = next(e for e in reversed(sink.events) if e.kind == "law_enacted")
        self.ids[ref] = enacted.data["law"]["id"]

    def _change(
        self, ctx: Context, state: WorldState, change: LawChange, sink: EventSink
    ) -> str | None:
        if change.op == "enact":
            assert change.law is not None
            problem = laws.enact(ctx, state, change.law, "authority", None, sink)
            if problem is None:
                self._remember(change.ref, sink)
            return problem
        law_id = self.ids[change.ref]
        if change.op == "amend":
            assert change.change is not None
            return laws.amend(ctx, state, law_id, change.change, "authority", None, sink)
        return laws.repeal(ctx, state, law_id, "authority", None, sink)

    @staticmethod
    def _check(problem: str | None, what: str) -> None:
        if problem is not None:
            raise LawChangeError(f"{what}: {problem}")


AUTHORITY_KEY = "authority"


def _blob(agents: Agents, authority: Authority | None) -> dict[str, Any]:
    """What a snapshot keeps of the agents, and of the authority's refs beside them."""
    blob = agents.to_dict()
    if authority is not None:
        blob[AUTHORITY_KEY] = authority.to_dict()
    return blob


def run(
    run_dir: RunDirectory,
    engine: Engine,
    state: WorldState,
    agents: Agents,
    until_tick: int,
    snapshot_every: int,
    *,
    stop_when_extinct: bool = True,
    authority: Authority | None = None,
) -> WorldState:
    if snapshot_every < 1:
        raise ValueError("snapshot_every must be at least 1")
    if until_tick < state.tick:
        raise ValueError(f"until_tick {until_tick} is before the current tick {state.tick}")
    log = run_dir.event_log
    if state.tick % snapshot_every == 0 and state.tick not in run_dir.snapshot_ticks():
        run_dir.save_snapshot(state, _blob(agents, authority))
    while state.tick < until_tick:
        if stop_when_extinct and not state.villagers:
            run_dir.save_snapshot(state, _blob(agents, authority))
            break
        tick = state.tick
        imposed = [] if authority is None else authority.apply(engine.context, state)
        state, stepped = engine.step(state, agents.intents(state))
        events = [*imposed, *(Event(e.tick, e.seq + len(imposed), e.kind, e.data) for e in stepped)]
        agents.observe(state, events)
        log.append_tick(tick, [*events, *agent_events(tick, len(events), agents.events())])
        if state.tick % snapshot_every == 0:
            run_dir.save_snapshot(state, _blob(agents, authority))
    return state


def resume(
    run_dir: RunDirectory, load: Callable[[dict[str, Any]], None] | None = None
) -> tuple[WorldState, dict[str, Any]]:
    """Restore the newest usable snapshot the event log covers; truncate the log to it.

    `load` receives the snapshot's agents blob. A snapshot whose world or agents blob cannot
    be restored is skipped, and the next older one is tried."""
    last = run_dir.event_log.last_tick()
    logged = 0 if last is None else last + 1
    for snapshot in run_dir.snapshots():
        path = run_dir.snapshot_path(snapshot.tick)
        if snapshot.tick > logged:
            run_dir.skip(path)
            continue
        try:
            state = WorldState.from_dict(snapshot.world)
            if load is not None:
                load(snapshot.agents)
        except (KeyError, TypeError, ValueError, AttributeError):
            run_dir.skip(path)
            continue
        run_dir.event_log.truncate_after(state.tick - 1)
        return state, snapshot.agents
    raise RunDirectoryError(f"{run_dir.path}: no usable snapshot to resume from")
